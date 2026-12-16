"""Native read/write schedule services for Honeywell Evohome (supports v0/v1/v2/v3 evohome-async)."""
from __future__ import annotations

import inspect
import json
import logging
import math
import re
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError
import homeassistant.helpers.config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import BATTERY_PERSISTENT, BATTERY_TARGETS, DOMAIN, HR92_GUARD, PUMPS
from .pump import CirculationPump

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = vol.Schema(
    {vol.Optional(DOMAIN): vol.Any(None, {})}, extra=vol.ALLOW_EXTRA
)

DAYS_OF_WEEK = [
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
]

GET_SCHEMA = vol.Schema({vol.Required("entity_id"): cv.entity_id})

SET_SCHEMA = vol.Schema(
    {
        vol.Required("entity_id"): cv.entity_id,
        vol.Required("days"): dict,
    }
)


def _find_evo_entity(hass: HomeAssistant, entity_id: str) -> tuple[Any, Any]:
    """Locate the HA entity and its underlying _evo_device across core or cloned integrations."""
    domain = entity_id.split(".", 1)[0]
    entity_comp = hass.data.get("entity_components", {}).get(domain)
    if entity_comp is None:
        raise HomeAssistantError(f"Component domain '{domain}' is not loaded.")

    entity = entity_comp.get_entity(entity_id)
    if entity is None:
        raise HomeAssistantError(f"Entity '{entity_id}' was not found.")

    evo_dev = (
        getattr(entity, "_evo_device", None)
        or getattr(entity, "evo_device", None)
        or getattr(entity, "_device", None)
    )
    if evo_dev is None:
        raise HomeAssistantError(
            f"Entity '{entity_id}' does not expose an Evohome device object."
        )
    return entity, evo_dev


def _to_plain_data(obj: Any) -> Any:
    """Unwrap strings, dataclasses, pydantic models, or custom objects into plain dicts/lists."""
    if obj is None:
        return None
    if isinstance(obj, str):
        try:
            return json.loads(obj)
        except ValueError:
            return obj
    if isinstance(obj, (int, float, bool)):
        return obj
    if isinstance(obj, list | tuple):
        return [_to_plain_data(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _to_plain_data(v) for k, v in obj.items()}
    for method_name in ("to_dict", "as_dict", "model_dump", "dict"):
        fn = getattr(obj, method_name, None)
        if callable(fn):
            try:
                return _to_plain_data(fn())
            except Exception:
                pass
    if hasattr(obj, "__dict__"):
        return {
            k: _to_plain_data(v)
            for k, v in vars(obj).items()
            if not k.startswith("_")
        }
    return obj


def _first_present(mapping: dict[str, Any], keys: tuple[str, ...], default: Any = None) -> Any:
    """Return the first matching key whose value is not None (safe for 0 / 0.0 values)."""
    for k in keys:
        if k in mapping and mapping[k] is not None:
            return mapping[k]
    return default


def _extract_daily_list(raw: Any) -> list[dict[str, Any]]:
    """Find the 7-day list regardless of wrapper key naming."""
    data = _to_plain_data(raw)
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in (
            "DailySchedules",
            "dailySchedules",
            "daily_schedules",
            "schedule",
            "schedules",
        ):
            val = data.get(key)
            if isinstance(val, list):
                return val
            if isinstance(val, dict):
                nested = _extract_daily_list(val)
                if nested:
                    return nested
        if any(d.lower() in {str(k).lower() for k in data} for d in DAYS_OF_WEEK):
            out = []
            for k, v in data.items():
                if isinstance(v, list):
                    out.append({"day_of_week": k, "switchpoints": v})
                elif isinstance(v, dict):
                    entry = dict(v)
                    entry.setdefault("day_of_week", k)
                    out.append(entry)
            return out
    return []


def _snap_time_to_10m(time_str: str) -> str:
    """Ensure HH:MM:00 format snapped to 10-minute increments required by Evohome hardware."""
    match = re.fullmatch(r"(\d{1,2}):(\d{2})(?::00)?", str(time_str).strip())
    if not match:
        raise HomeAssistantError(f"Invalid switchpoint time: {time_str!r}.")
    hour, minute = (int(part) for part in match.groups())
    if hour > 23 or minute > 59:
        raise HomeAssistantError(f"Invalid switchpoint time: {time_str!r}.")
    snapped_min = min(50, int(round(minute / 10.0) * 10))
    return f"{hour:02d}:{snapped_min:02d}:00"


def _normalize_schedule(raw: Any, is_dhw: bool) -> dict[str, list[dict[str, Any]]]:
    """Convert PascalCase, camelCase, or snake_case TCC schedule data into a uniform dict."""
    daily_list = _extract_daily_list(raw)
    normalized: dict[str, list[dict[str, Any]]] = {d: [] for d in DAYS_OF_WEEK}

    for day_entry in daily_list:
        if not isinstance(day_entry, dict):
            continue

        raw_day = _first_present(
            day_entry, ("DayOfWeek", "dayOfWeek", "day_of_week", "day")
        )
        if hasattr(raw_day, "value"):
            raw_day = raw_day.value

        day_name: str | None = None
        if isinstance(raw_day, int) and 0 <= raw_day <= 6:
            day_name = DAYS_OF_WEEK[raw_day]
        elif raw_day is not None:
            s_day = str(raw_day).split(".")[-1].strip()
            if s_day.isdigit() and 0 <= int(s_day) <= 6:
                day_name = DAYS_OF_WEEK[int(s_day)]
            else:
                day_name = next(
                    (d for d in DAYS_OF_WEEK if d.lower().startswith(s_day[:3].lower())),
                    None,
                )

        if not day_name:
            continue

        sps = _first_present(
            day_entry,
            ("Switchpoints", "switchpoints", "switch_points", "time_slots"),
            default=[],
        )
        parsed_sps = []
        for sp in sps:
            if not isinstance(sp, dict):
                continue
            t_raw = _first_present(sp, ("TimeOfDay", "timeOfDay", "time_of_day", "time"))
            if t_raw is None:
                raise HomeAssistantError(f"{day_name} contains a switchpoint without a time.")
            hh_mm = ":".join(str(t_raw).split(":")[:2])
            _snap_time_to_10m(hh_mm)
            if is_dhw:
                state_raw = _first_present(
                    sp,
                    ("DhwState", "dhwState", "dhw_state", "state"),
                )
                if hasattr(state_raw, "value"):
                    state_raw = state_raw.value
                if str(state_raw).lower() not in ("on", "off", "true", "false", "1", "0"):
                    raise HomeAssistantError(f"{day_name} contains an invalid hot-water state.")
                parsed_sps.append(
                    {
                        "time": hh_mm,
                        "state": "On" if str(state_raw).lower() in ("on", "true", "1") else "Off",
                    }
                )
            else:
                temp_raw = _first_present(
                    sp,
                    (
                        "heatSetpoint",
                        "heat_setpoint",
                        "TargetTemperature",
                        "targetTemperature",
                        "target_temperature",
                        "temperature",
                    ),
                )
                try:
                    temperature = float(temp_raw)
                except (TypeError, ValueError) as err:
                    raise HomeAssistantError(
                        f"{day_name} contains an invalid temperature."
                    ) from err
                if (
                    not math.isfinite(temperature)
                    or not 5 <= temperature <= 35
                    or not (temperature * 2).is_integer()
                ):
                    raise HomeAssistantError(f"{day_name} contains an invalid temperature.")
                parsed_sps.append(
                    {
                        "time": hh_mm,
                        "temp": round(temperature * 2) / 2,
                    }
                )

        parsed_sps.sort(key=lambda x: x["time"])
        if normalized[day_name]:
            raise HomeAssistantError(f"The schedule contains duplicate {day_name} entries.")
        normalized[day_name] = parsed_sps

    for day_name, slots in normalized.items():
        if not slots or len(slots) > 6:
            raise HomeAssistantError(f"The schedule has an invalid number of switchpoints for {day_name}.")
        times = [_snap_time_to_10m(slot["time"]) for slot in slots]
        if len(set(times)) != len(times):
            raise HomeAssistantError(f"{day_name} contains duplicate switchpoint times.")
    return normalized


def _build_native_payload(
    days_input: dict[str, Any], sample_raw: Any, is_dhw: bool
) -> Any:
    """Mirror the exact key casing & day indexing expected by this entity's evohome-async version."""
    sample = _to_plain_data(sample_raw)

    wrapper_key: str | None = "dailySchedules"
    day_key = "dayOfWeek"
    day_as_int = False
    sp_list_key = "switchpoints"
    time_key = "timeOfDay"
    val_key = "dhwState" if is_dhw else "heatSetpoint"

    sample_list: list[dict[str, Any]] = []
    if isinstance(sample, dict):
        for wk in ("DailySchedules", "dailySchedules", "daily_schedules"):
            if wk in sample and isinstance(sample[wk], list):
                wrapper_key = wk
                sample_list = sample[wk]
                break
    elif isinstance(sample, list):
        wrapper_key = None
        sample_list = sample

    if sample_list and isinstance(sample_list[0], dict):
        first_day = sample_list[0]
        for dk in ("DayOfWeek", "dayOfWeek", "day_of_week"):
            if dk in first_day:
                day_key = dk
                day_as_int = isinstance(first_day[dk], int)
                break
        for sk in ("Switchpoints", "switchpoints", "switch_points"):
            if sk in first_day:
                sp_list_key = sk
                break
        for d_item in sample_list:
            sps = d_item.get(sp_list_key, [])
            if sps and isinstance(sps[0], dict):
                sp0 = sps[0]
                for tk in ("TimeOfDay", "timeOfDay", "time_of_day"):
                    if tk in sp0:
                        time_key = tk
                        break
                if is_dhw:
                    for vk in ("DhwState", "dhwState", "dhw_state", "state"):
                        if vk in sp0:
                            val_key = vk
                            break
                else:
                    for vk in (
                        "heatSetpoint",
                        "heat_setpoint",
                        "TargetTemperature",
                        "targetTemperature",
                        "target_temperature",
                    ):
                        if vk in sp0:
                            val_key = vk
                            break
                break

    out_daily = []
    for idx, day_name in enumerate(DAYS_OF_WEEK):
        raw_slots = days_input.get(day_name, [])
        if not isinstance(raw_slots, list) or not raw_slots:
            raise HomeAssistantError(
                f"{day_name} must have at least 1 switchpoint (Evohome minimum)."
            )
        if len(raw_slots) > 6:
            raise HomeAssistantError(
                f"{day_name} has {len(raw_slots)} switchpoints; Evohome allows max 6."
            )

        dedup_by_time: dict[str, dict[str, Any]] = {}
        for slot in raw_slots:
            if not isinstance(slot, dict) or "time" not in slot:
                raise HomeAssistantError(f"{day_name} contains a switchpoint without a time.")
            snapped_time = _snap_time_to_10m(slot["time"])
            if snapped_time in dedup_by_time:
                raise HomeAssistantError(f"{day_name} contains duplicate switchpoint times.")
            sp_obj: dict[str, Any] = {time_key: snapped_time}
            if is_dhw:
                state_str = str(slot.get("state", "")).capitalize()
                if state_str not in ("On", "Off"):
                    raise HomeAssistantError(f"{day_name} contains an invalid hot-water state.")
                sp_obj[val_key] = state_str
            else:
                try:
                    temp_val = float(slot["temp"])
                except (KeyError, TypeError, ValueError) as err:
                    raise HomeAssistantError(f"{day_name} contains an invalid temperature.") from err
                if (
                    not math.isfinite(temp_val)
                    or not 5 <= temp_val <= 35
                    or not (temp_val * 2).is_integer()
                ):
                    raise HomeAssistantError(f"{day_name} contains an invalid temperature.")
                sp_obj[val_key] = round(temp_val * 2) / 2
            dedup_by_time[snapped_time] = sp_obj

        sorted_sps = [dedup_by_time[t] for t in sorted(dedup_by_time.keys())]
        out_daily.append(
            {
                day_key: idx if day_as_int else day_name,
                sp_list_key: sorted_sps,
            }
        )

    if wrapper_key is None:
        return out_daily
    return {wrapper_key: out_daily}


async def _call_evo_api(entity: Any, coro: Any) -> Any:
    """Execute coroutine via coordinator/broker wrapper if available, else directly."""
    coordinator = getattr(entity, "coordinator", None)
    if coordinator is not None and hasattr(coordinator, "call_client_api"):
        return await coordinator.call_client_api(coro)
    broker = getattr(entity, "_evo_broker", None)
    if broker is not None and hasattr(broker, "call_client_api"):
        return await broker.call_client_api(coro)
    return await coro


async def _fetch_raw_schedule(entity: Any, evo_dev: Any) -> Any:
    """Call get_schedule() and fall back to evo_dev.schedule if get_schedule() mutates in place."""
    raw_sched = await _call_evo_api(entity, evo_dev.get_schedule())
    if not raw_sched:
        for attr in ("schedule", "_schedule", "daily_schedules"):
            candidate = getattr(evo_dev, attr, None)
            if candidate:
                raw_sched = candidate
                break
    return raw_sched


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up schedule actions for YAML and UI installations."""
    hass.data[DOMAIN] = {"yaml": DOMAIN in config, "registered": False}
    if DOMAIN in config:
        _register_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Enable schedule actions for a UI configuration entry."""
    _register_services(hass)
    pumps = {key: CirculationPump(hass, config)
             for key, config in entry.options.get(PUMPS, {}).items()}
    hass.data[DOMAIN]["pumps"] = pumps
    await hass.config_entries.async_forward_entry_setups(entry, ["sensor", "binary_sensor"])
    for pump in pumps.values():
        await pump.async_start()
    if BATTERY_TARGETS in entry.options or BATTERY_PERSISTENT in entry.options:
        from .battery import BatteryNotifications

        notifier = BatteryNotifications(hass, entry)
        await notifier.async_start()
        hass.data[DOMAIN]["battery_notifier"] = notifier
    if entry.options.get(HR92_GUARD, False):
        from .hr92_guard import HR92ResetGuard

        guard = HR92ResetGuard(hass, entry)
        await guard.async_start()
        hass.data[DOMAIN]["hr92_guard"] = guard
    entry.async_on_unload(entry.add_update_listener(_reload_entry))
    return True


async def _reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Remove actions unless YAML configuration still requires them."""
    if not await hass.config_entries.async_unload_platforms(entry, ["sensor", "binary_sensor"]):
        return False
    guard = hass.data[DOMAIN].pop("hr92_guard", None)
    if guard is not None:
        await guard.async_stop()
    notifier = hass.data[DOMAIN].pop("battery_notifier", None)
    if notifier is not None:
        await notifier.async_stop()
    for pump in hass.data[DOMAIN].pop("pumps", {}).values():
        await pump.async_stop()
    if not hass.data[DOMAIN]["yaml"]:
        hass.services.async_remove(DOMAIN, "get_schedule")
        hass.services.async_remove(DOMAIN, "set_schedule")
        hass.data[DOMAIN]["registered"] = False
    return True


def _register_services(hass: HomeAssistant) -> None:
    """Register actions once for YAML and UI setups."""
    if hass.data[DOMAIN]["registered"]:
        return
    async def handle_get_schedule(call: ServiceCall) -> ServiceResponse:
        entity_id: str = call.data["entity_id"]
        entity, evo_dev = _find_evo_entity(hass, entity_id)
        is_dhw = entity_id.startswith("water_heater.")

        try:
            raw_sched = await _fetch_raw_schedule(entity, evo_dev)
        except Exception as err:
            _LOGGER.exception("Failed fetching Evohome schedule for %s", entity_id)
            raise HomeAssistantError(f"Evohome schedule read failed: {err}") from err

        days = _normalize_schedule(raw_sched, is_dhw=is_dhw)

        return {
            "entity_id": entity_id,
            "is_dhw": is_dhw,
            "days": days,
        }

    async def handle_set_schedule(call: ServiceCall) -> None:
        entity_id: str = call.data["entity_id"]
        days_input: dict[str, Any] = call.data["days"]
        entity, evo_dev = _find_evo_entity(hass, entity_id)
        is_dhw = entity_id.startswith("water_heater.")

        sample_raw = getattr(evo_dev, "schedule", None) or getattr(
            evo_dev, "_schedule", None
        )
        if not sample_raw:
            sample_raw = await _fetch_raw_schedule(entity, evo_dev)

        payload = _build_native_payload(days_input, sample_raw, is_dhw=is_dhw)

        sig = inspect.signature(evo_dev.set_schedule)
        params = list(sig.parameters.values())
        wants_str = bool(params and params[0].annotation in (str, "str"))

        arg_to_send = json.dumps(payload) if wants_str else payload
        try:
            await _call_evo_api(entity, evo_dev.set_schedule(arg_to_send))
        except (TypeError, ValueError):
            alt_arg = payload if wants_str else json.dumps(payload)
            await _call_evo_api(entity, evo_dev.set_schedule(alt_arg))
        except Exception as err:
            _LOGGER.exception("Failed writing Evohome schedule for %s", entity_id)
            raise HomeAssistantError(f"Evohome schedule write failed: {err}") from err

        coordinator = getattr(entity, "coordinator", None)
        if coordinator is not None and hasattr(coordinator, "async_request_refresh"):
            await coordinator.async_request_refresh()

    hass.services.async_register(
        DOMAIN,
        "get_schedule",
        handle_get_schedule,
        schema=GET_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )

    hass.services.async_register(
        DOMAIN,
        "set_schedule",
        handle_set_schedule,
        schema=SET_SCHEMA,
    )

    hass.data[DOMAIN]["registered"] = True
