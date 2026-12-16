"""Notify about Evohome faults and their recovery."""

import asyncio
import hashlib
import logging
from collections.abc import Mapping

from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import (
    TrackStates,
    async_call_later,
    async_track_state_change_filtered,
)
from homeassistant.helpers.storage import Store

from . import _find_evo_entity
from .const import DOMAIN
from .notifications import PERSISTENT as _PERSISTENT, notification_targets, send_notification
from .zone import active_faults

_LOGGER = logging.getLogger(__name__)
_RETRY_SECONDS = 60


class BatteryNotifications:
    """Track each fault and its delivery independently."""

    def __init__(self, hass, entry):
        self.hass = hass
        self.entry = entry
        self.targets = notification_targets(entry)
        self.store = Store(hass, 1, f"{DOMAIN}.battery_notifications")
        self.registry = er.async_get(hass)
        self.sent = {}
        self.lock = asyncio.Lock()
        self.remove_tracker = None
        self.remove_retry = None
        self.tasks = set()
        self.stopped = False

    async def async_start(self):
        saved = await self.store.async_load()
        if saved is not None:
            if not isinstance(saved, dict) or any(
                not isinstance(key, str) or not self._valid_saved(value)
                for key, value in saved.items()
            ):
                raise ValueError("Invalid Evohome Plus fault notification storage")
            self.sent = saved
        tracker = async_track_state_change_filtered(
            self.hass, TrackStates(all_states=False, entities=set(), domains={"climate", "water_heater"}),
            self._changed,
        )
        self.remove_tracker = tracker.async_remove
        await self._check_all()

    async def async_stop(self):
        self.stopped = True
        if self.remove_tracker:
            self.remove_tracker()
        if self.remove_retry:
            self.remove_retry()
        for task in self.tasks:
            task.cancel()
        if self.tasks:
            await asyncio.gather(*self.tasks, return_exceptions=True)

    def _schedule(self, coro):
        task = self.hass.async_create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    @callback
    def _changed(self, event):
        state = event.data["new_state"]
        if state is not None and not self.stopped:
            self._schedule(self._process(state))

    @callback
    def _retry(self, _now):
        self.remove_retry = None
        if not self.stopped:
            self._schedule(self._check_all())

    def _schedule_retry(self):
        if self.remove_retry is None and not self.stopped:
            self.remove_retry = async_call_later(self.hass, _RETRY_SECONDS, self._retry)

    async def _check_all(self):
        for domain in ("climate", "water_heater"):
            for state in self.hass.states.async_all(domain):
                await self._process(state)

    @staticmethod
    def _valid_saved(value):
        if isinstance(value, list):
            return all(isinstance(item, str) for item in value)
        if not isinstance(value, dict):
            return False
        return all(
            isinstance(key, str) and isinstance(record, dict)
            and isinstance(record.get("type"), str)
            and isinstance(record.get("cleared"), bool)
            and isinstance(record.get("legacy"), bool)
            and isinstance(record.get("sent"), list)
            and isinstance(record.get("recovered"), list)
            and all(isinstance(item, str) for item in record["sent"] + record["recovered"])
            for key, record in value.items()
        )

    @staticmethod
    def _fault_key(fault):
        return "".join(char for char in fault.lower() if char.isalnum())

    @staticmethod
    def _record(fault, sent=None, legacy=False):
        return {"type": fault, "sent": list(sent or []), "recovered": [],
                "cleared": False, "legacy": legacy}

    @staticmethod
    def _notification_id(source_id, fault_key, record):
        if record["legacy"]:
            return f"{DOMAIN}_battery_{source_id}"
        digest = hashlib.sha256(fault_key.encode("utf-8")).hexdigest()[:16]
        return f"{DOMAIN}_fault_{source_id}_{digest}"

    def _location_name(self, state, source):
        zone_name = state.attributes.get("friendly_name") or state.entity_id
        status = state.attributes.get("status")
        if (isinstance(status, Mapping) and status.get("system_id")
                and not status.get("zone_id") and not status.get("dhw_id")):
            return zone_name
        try:
            zone, _ = _find_evo_entity(self.hass, state.entity_id)
        except HomeAssistantError as err:
            _LOGGER.warning("Cannot identify the controller for %s: %s", state.entity_id, err)
            return zone_name
        controller = getattr(zone, "_evo_tcs", None)
        if controller is None:
            _LOGGER.warning("Cannot identify the controller for %s", state.entity_id)
            return zone_name

        matches = []
        for candidate in self.hass.states.async_all("climate"):
            status = candidate.attributes.get("status")
            if not isinstance(status, Mapping) or not status.get("system_id"):
                continue
            try:
                _, device = _find_evo_entity(self.hass, candidate.entity_id)
            except HomeAssistantError:
                continue
            if device is controller:
                matches.append(candidate)

        if len(matches) > 1:
            matching_sources = []
            for candidate in matches:
                candidate_source = self.registry.async_get(candidate.entity_id)
                if candidate_source is not None and (
                    candidate_source.platform == source.platform
                    and candidate_source.config_entry_id == source.config_entry_id
                ):
                    matching_sources.append(candidate)
            matches = matching_sources

        if len(matches) != 1:
            _LOGGER.warning("Cannot uniquely identify the controller for %s", state.entity_id)
            return zone_name
        controller_state = matches[0]
        controller_name = controller_state.attributes.get("friendly_name") or controller_state.entity_id
        return f"{controller_name} — {zone_name}"

    async def _send(self, state, target, title, message, notification_id):
        try:
            await send_notification(self.hass, target, title, message, notification_id)
        except (HomeAssistantError, OSError, TimeoutError, ValueError) as err:
            _LOGGER.error("Cannot send fault notification for %s to %s: %s", state.entity_id, target, err)
            self._schedule_retry()
            return False
        return True

    @staticmethod
    def _message(fault, location, cleared=False):
        key = BatteryNotifications._fault_key(fault)
        if "lowbattery" in key:
            title = "🪫 Low Battery"
            description = "Low battery"
        elif "communicationlost" in key:
            title = "⚠️ Communication Lost"
            description = "Communication lost"
        else:
            title = "⚠️ Evohome Fault"
            description = f"Evohome fault ({fault})"
        if "actuator" in key:
            device = "Radiator Valve (TRV)"
        elif "sensor" in key:
            device = "Wall Thermostat / Sensor"
        else:
            device = "Device"
        if cleared:
            return f"✅ Fault Cleared: {location}", f"{description} cleared: {location} {device}."
        return f"{title}: {location}", f"{description} detected: {location} {device}."

    async def _process(self, state):
        status = state.attributes.get("status")
        if not isinstance(status, Mapping) or not any(
            status.get(key) for key in ("zone_id", "system_id", "dhw_id")
        ):
            return
        faults = active_faults(state)
        if faults is None:
            return
        source = self.registry.async_get(state.entity_id)
        if source is None:
            _LOGGER.warning("Cannot notify about %s: source is not in the entity registry", state.entity_id)
            return
        async with self.lock:
            key = source.id
            current = {self._fault_key(fault): fault for fault in faults}
            existing = self.sent.get(key)
            if isinstance(existing, list):
                legacy_types = [fault for fault in faults if "lowbattery" in self._fault_key(fault)]
                if not legacy_types:
                    legacy_types = ["LowBattery"]
                existing = {
                    self._fault_key(fault): self._record(fault, existing, True)
                    for fault in legacy_types
                }
                self.sent[key] = existing
                await self.store.async_save(self.sent)
            records = existing if existing is not None else {}
            if not records and not current:
                return
            self.sent[key] = records
            location = None

            for fault_key in list(records):
                record = records[fault_key]
                if fault_key in current and not record["cleared"]:
                    continue
                if not record["cleared"]:
                    record["cleared"] = True
                    await self.store.async_save(self.sent)
                location = location or self._location_name(state, source)
                title, message = self._message(record["type"], location, cleared=True)
                notification_id = self._notification_id(key, fault_key, record)
                for target in record["sent"]:
                    if target not in self.targets or target in record["recovered"]:
                        continue
                    if await self._send(state, target, title, message, f"{notification_id}_cleared"):
                        record["recovered"].append(target)
                        await self.store.async_save(self.sent)
                if any(target in self.targets and target not in record["recovered"]
                       for target in record["sent"]):
                    continue
                other_legacy = record["legacy"] and any(
                    other_key != fault_key and other["legacy"] and _PERSISTENT in other["sent"]
                    for other_key, other in records.items()
                )
                if _PERSISTENT in record["sent"] and not other_legacy:
                    try:
                        await self.hass.services.async_call(
                            "persistent_notification", "dismiss",
                            {"notification_id": notification_id}, blocking=True,
                        )
                    except (HomeAssistantError, OSError, TimeoutError) as err:
                        _LOGGER.error("Cannot dismiss fault notification for %s: %s", state.entity_id, err)
                        self._schedule_retry()
                        continue
                del records[fault_key]
                if not records and not current:
                    del self.sent[key]
                await self.store.async_save(self.sent)

            for fault_key, fault in current.items():
                record = records.get(fault_key)
                if record is not None and record["cleared"]:
                    continue
                if record is None:
                    record = self._record(fault)
                    records[fault_key] = record
                    self.sent[key] = records
                    await self.store.async_save(self.sent)
                if all(target in record["sent"] for target in self.targets):
                    continue
                location = location or self._location_name(state, source)
                title, message = self._message(fault, location)
                notification_id = self._notification_id(key, fault_key, record)
                for target in self.targets:
                    if target in record["sent"]:
                        continue
                    if await self._send(state, target, title, message, notification_id):
                        record["sent"].append(target)
                        await self.store.async_save(self.sent)
