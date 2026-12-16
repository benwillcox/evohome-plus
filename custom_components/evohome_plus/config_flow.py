"""UI setup for Evohome Plus."""

from datetime import time
from uuid import uuid4

from homeassistant import config_entries
from homeassistant.data_entry_flow import section
from homeassistant.helpers import selector
import voluptuous as vol

from .const import (
    BATTERY_PERSISTENT, BATTERY_TARGETS, DEFAULT_OFF_TEMPERATURE, HR92_AUTO_RESTORE,
    HR92_GUARD, OFF_TEMPERATURE, PUMPS,
)

# Dynamic section names cannot use static Home Assistant translation keys.
_PUMP_LABELS = {
    "name": "Name",
    "controller": "Evohome system controller",
    "water_heater": "Evohome hot-water entity",
    "relay": "Pump relay",
    "run_minutes": "Run for (minutes)",
    "interval_minutes": "Start-to-start interval (minutes)",
    "schedule_mode": "Operating window",
    "window_start": "Custom window start",
    "window_end": "Custom window end",
    "enabled": "Enabled",
}

_PUMP_DEFAULTS = {
    "schedule_mode": "hot_water",
    "window_start": "06:00:00",
    "window_end": "22:00:00",
}


def _temperature(value):
    value = vol.Coerce(float)(value)
    if not 5 <= value <= 10 or not (value * 2).is_integer():
        raise vol.Invalid("Temperature must be between 5 and 10 in 0.5 degree steps")
    return value


class EvohomePlusConfigFlow(config_entries.ConfigFlow, domain="evohome_plus"):
    """Create one configuration entry without requesting additional credentials."""

    VERSION = 1

    @staticmethod
    def async_get_options_flow(config_entry):
        return EvohomePlusOptionsFlow(config_entry)

    async def async_step_user(self, user_input=None):
        """Confirm the integration setup."""
        if self._async_current_entries():
            return self.async_abort(reason="already_configured")
        if user_input is not None:
            return self.async_create_entry(title="Evohome Plus", data={})
        return self.async_show_form(step_id="user")


class EvohomePlusOptionsFlow(config_entries.OptionsFlow):
    def __init__(self, config_entry):
        self._entry = config_entry
        self._draft = {
            **config_entry.options,
            PUMPS: {key: dict(pump) for key, pump in config_entry.options.get(PUMPS, {}).items()},
        }
        self._removed = []

    @staticmethod
    def _number(minimum, maximum, step=1, unit="min"):
        return selector.NumberSelector(selector.NumberSelectorConfig(
            min=minimum, max=maximum, step=step, mode=selector.NumberSelectorMode.BOX,
            unit_of_measurement=unit,
        ))

    @staticmethod
    def _pump_values(values, labels):
        return {key: values.get(label, _PUMP_DEFAULTS.get(key)) for key, label in labels.items()}

    @staticmethod
    def _validate_pump(values):
        run = float(values["run_minutes"])
        interval = float(values["interval_minutes"])
        if not (run.is_integer() and interval.is_integer() and 1 <= run < interval <= 1440):
            raise ValueError
        if not isinstance(values["name"], str) or not values["name"].strip():
            raise ValueError
        if not isinstance(values["enabled"], bool):
            raise ValueError
        for key, domain in (("controller", "climate."), ("water_heater", "water_heater."), ("relay", "switch.")):
            if not isinstance(values[key], str) or not values[key].startswith(domain):
                raise ValueError
        mode = values.get("schedule_mode", "hot_water")
        if mode not in ("hot_water", "custom"):
            raise ValueError
        start = time.fromisoformat(values.get("window_start", _PUMP_DEFAULTS["window_start"]))
        end = time.fromisoformat(values.get("window_end", _PUMP_DEFAULTS["window_end"]))
        if start.tzinfo is not None or end.tzinfo is not None or start.second or end.second or start.microsecond or end.microsecond or start == end:
            raise ValueError
        return {**values, "name": values["name"].strip(),
                "run_minutes": int(run), "interval_minutes": int(interval),
                "schedule_mode": mode, "window_start": start.isoformat(),
                "window_end": end.isoformat()}

    @staticmethod
    def _pump_schema(values, labels):
        def required(key, default=None):
            if key in values:
                return vol.Required(labels[key], default=values[key])
            if default is not None:
                return vol.Required(labels[key], default=default)
            return vol.Required(labels[key])

        schema = {
            required("name", ""): str,
            required("controller"): selector.EntitySelector(selector.EntitySelectorConfig(domain="climate")),
            required("water_heater"): selector.EntitySelector(selector.EntitySelectorConfig(domain="water_heater")),
            required("relay"): selector.EntitySelector(selector.EntitySelectorConfig(domain="switch")),
            required("run_minutes", 5): EvohomePlusOptionsFlow._number(1, 1439),
            required("interval_minutes", 60): EvohomePlusOptionsFlow._number(1, 1440),
            required("schedule_mode", "hot_water"): selector.SelectSelector(selector.SelectSelectorConfig(
                options=[
                    {"value": "hot_water", "label": "Evohome hot-water schedule"},
                    {"value": "custom", "label": "Custom daily window"},
                ]
            )),
            required("window_start", _PUMP_DEFAULTS["window_start"]): selector.TimeSelector(),
            required("window_end", _PUMP_DEFAULTS["window_end"]): selector.TimeSelector(),
            required("enabled", True): selector.BooleanSelector(),
        }
        return vol.Schema(schema)

    def _sections(self):
        return {
            f"Hot water circulation pump {index}: {pump['name']}": key
            for index, (key, pump) in enumerate(self._draft[PUMPS].items(), 1)
        }

    def _notification_options(self):
        hass = getattr(self, "hass", None)
        options = {}
        if hass is not None:
            for state in hass.states.async_all("notify"):
                options[f"entity:{state.entity_id}"] = (
                    f"{state.attributes.get('friendly_name', state.entity_id)} ({state.entity_id})"
                )
            services = hass.services.async_services().get("notify", {})
            for service in services:
                if service not in ("notify", "send_message", "persistent_notification", "reload"):
                    options[f"service:{service}"] = f"notify.{service}"
        for target in self._draft.get(BATTERY_TARGETS, []):
            options.setdefault(target, f"{target} (unavailable)")
        return [{"value": key, "label": label} for key, label in sorted(options.items())]

    async def async_step_init(self, user_input=None):
        sections = self._sections()
        errors = {}
        notification_options = self._notification_options()
        if user_input is not None:
            try:
                temperature = _temperature(user_input[OFF_TEMPERATURE])
            except (KeyError, vol.Invalid, TypeError, ValueError):
                errors["base"] = "invalid_temperature"
            else:
                pumps = {}
                try:
                    for title, key in sections.items():
                        values = user_input[title]
                        pump = self._validate_pump(self._pump_values(values, _PUMP_LABELS))
                        pumps[key] = {**self._draft[PUMPS][key], **pump}
                    if len({pump["relay"] for pump in pumps.values()}) != len(pumps):
                        errors["base"] = "duplicate_relay"
                except (KeyError, TypeError, ValueError):
                    errors["base"] = "invalid_pump"
                action = user_input.get("action")
                if action not in ("save", "add", "remove") or (action == "remove" and not pumps):
                    errors["base"] = "invalid_action"
                targets = user_input.get(BATTERY_TARGETS, [])
                persistent = user_input.get(BATTERY_PERSISTENT, False)
                guard = user_input.get(HR92_GUARD, False)
                auto_restore = user_input.get(HR92_AUTO_RESTORE, False)
                allowed = {option["value"] for option in notification_options}
                if (not isinstance(targets, list) or
                        any(not isinstance(target, str) or target not in allowed for target in targets) or
                        len(set(targets)) != len(targets) or not isinstance(persistent, bool)):
                    errors["base"] = "invalid_notification"
                elif not isinstance(guard, bool) or not isinstance(auto_restore, bool):
                    errors["base"] = "invalid_guard"
                elif auto_restore and not guard:
                    errors["base"] = "guard_disabled"
                elif guard and not targets and not persistent:
                    errors["base"] = "guard_needs_notification"
                if not errors:
                    self._draft[OFF_TEMPERATURE] = temperature
                    self._draft[PUMPS] = pumps
                    self._draft[BATTERY_TARGETS] = targets
                    self._draft[BATTERY_PERSISTENT] = persistent
                    self._draft[HR92_GUARD] = guard
                    self._draft[HR92_AUTO_RESTORE] = auto_restore
                    if action == "add":
                        return await self.async_step_add_pump()
                    if action == "remove":
                        return await self.async_step_remove_pump()
                    return self.async_create_entry(title="", data=self._draft)

        values = user_input or {}
        schema = {
            vol.Required(OFF_TEMPERATURE, default=values.get(
                OFF_TEMPERATURE, self._draft.get(OFF_TEMPERATURE, DEFAULT_OFF_TEMPERATURE)
            )): self._number(5, 10, 0.5, "°C"),
            vol.Required(BATTERY_TARGETS, default=values.get(
                BATTERY_TARGETS, self._draft.get(BATTERY_TARGETS, [])
            )): selector.SelectSelector(selector.SelectSelectorConfig(
                options=notification_options, multiple=True,
            )),
            vol.Required(BATTERY_PERSISTENT, default=values.get(
                BATTERY_PERSISTENT, self._draft.get(BATTERY_PERSISTENT, False)
            )): selector.BooleanSelector(),
            vol.Required(HR92_GUARD, default=values.get(
                HR92_GUARD, self._draft.get(HR92_GUARD, False)
            )): selector.BooleanSelector(),
            vol.Required(HR92_AUTO_RESTORE, default=values.get(
                HR92_AUTO_RESTORE, self._draft.get(HR92_AUTO_RESTORE, False)
            )): selector.BooleanSelector(),
        }
        for title, key in sections.items():
            pump = self._draft[PUMPS][key]
            entered = values.get(title, {})
            defaults = {
                name: entered.get(label, pump.get(name, _PUMP_DEFAULTS.get(name)))
                for name, label in _PUMP_LABELS.items()
            }
            schema[vol.Required(title)] = section(self._pump_schema(defaults, _PUMP_LABELS))
        actions = [
            {"value": "save", "label": "Save settings"},
            {"value": "add", "label": "Add hot water circulation pump"},
        ]
        if sections:
            actions.append({"value": "remove", "label": "Remove hot water circulation pump"})
        schema[vol.Required("action", default=values.get("action", "save"))] = selector.SelectSelector(
            selector.SelectSelectorConfig(options=actions)
        )
        return self.async_show_form(step_id="init", data_schema=vol.Schema(schema), errors=errors)

    async def async_step_remove_pump(self, user_input=None):
        errors = {}
        if user_input is not None:
            key = user_input.get("pump")
            if key not in self._draft[PUMPS]:
                errors["base"] = "invalid_pump_selection"
            else:
                self._removed = [self._draft[PUMPS].pop(key)["name"]]
                return await self.async_step_confirm_remove()
        options = [
            {"value": key, "label": f"{pump['name']} ({pump['relay']})"}
            for key, pump in self._draft[PUMPS].items()
        ]
        return self.async_show_form(
            step_id="remove_pump",
            data_schema=vol.Schema({
                vol.Required("pump"): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=options)
                )
            }),
            errors=errors,
        )

    async def async_step_confirm_remove(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="", data=self._draft)
        return self.async_show_form(
            step_id="confirm_remove", data_schema=vol.Schema({}),
            description_placeholders={"pumps": ", ".join(self._removed)},
        )

    async def async_step_add_pump(self, user_input=None):
        errors = {}
        if user_input is not None:
            try:
                pump = self._validate_pump(user_input)
            except (KeyError, TypeError, ValueError):
                errors["base"] = "invalid_pump"
            else:
                if any(existing["relay"] == pump["relay"] for existing in self._draft[PUMPS].values()):
                    errors["base"] = "duplicate_relay"
                else:
                    self._draft[PUMPS][uuid4().hex] = pump
                    return await self.async_step_init()
        labels = {key: key for key in _PUMP_LABELS}
        return self.async_show_form(
            step_id="add_pump", data_schema=self._pump_schema(user_input or {}, labels),
            errors=errors,
        )
