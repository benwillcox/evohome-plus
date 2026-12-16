"""Detect possible HR92 resets and optionally restore the schedule."""

import asyncio
import logging
import math
from collections.abc import Mapping

from homeassistant.const import UnitOfTemperature
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import TrackStates, async_track_state_change_filtered

from .const import DOMAIN, HR92_AUTO_RESTORE
from .notifications import notification_targets, send_notification

_LOGGER = logging.getLogger(__name__)
_SAFETY_SECONDS = 8
_VERIFY_SECONDS = 180
_MAX_PENDING = 20


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _scheduled(state):
    status = state.attributes.get("status")
    if not isinstance(status, Mapping):
        return None
    setpoints = status.get("setpoints")
    if not isinstance(setpoints, Mapping):
        return None
    return _number(setpoints.get("this_sp_temp"))


def _available(state):
    return state is not None and state.state not in ("unknown", "unavailable")


class HR92ResetGuard:
    """Watch standard Evohome zones for a possible 20°C reset."""

    def __init__(self, hass, entry):
        self.hass = hass
        self.targets = notification_targets(entry)
        self.auto_restore = entry.options.get(HR92_AUTO_RESTORE, False)
        self.registry = er.async_get(hass)
        self.tasks = set()
        self.waiters = {}
        self.remove_tracker = None
        self.stopped = False

    async def async_start(self):
        if not self.targets:
            raise ValueError("HR92 reset guard requires a notification destination")
        tracker = async_track_state_change_filtered(
            self.hass, TrackStates(all_states=False, entities=set(), domains={"climate"}),
            self._changed,
        )
        self.remove_tracker = tracker.async_remove

    async def async_stop(self):
        self.stopped = True
        if self.remove_tracker:
            self.remove_tracker()
        for task in self.tasks:
            task.cancel()
        if self.tasks:
            await asyncio.gather(*self.tasks, return_exceptions=True)

    def _temperature(self, state):
        value = _number(state.attributes.get("temperature"))
        if value is None:
            return None
        unit = self.hass.config.units.temperature_unit
        if unit == UnitOfTemperature.CELSIUS:
            return value
        if unit == UnitOfTemperature.FAHRENHEIT:
            return (value - 32) * 5 / 9
        _LOGGER.error("Cannot check HR92 resets with unsupported temperature unit %s", unit)
        return None

    @callback
    def _changed(self, event):
        if self.stopped:
            return
        old = event.data["old_state"]
        new = event.data["new_state"]
        if _available(new) and new.attributes.get("preset_mode") == "none":
            for waiter in self.waiters.get(new.entity_id, ()):
                waiter.set()
        if not _available(old) or not _available(new):
            return
        source = self.registry.async_get(new.entity_id)
        if source is None or source.platform != "evohome":
            return
        status = new.attributes.get("status")
        if (not isinstance(status, Mapping) or not status.get("zone_id")
                or not isinstance(status.get("setpoints"), Mapping)):
            return
        context = new.context
        if (context.user_id is not None or context.parent_id is not None
                or self._temperature(old) is None
                or self._temperature(old) == 20
                or self._temperature(new) != 20
                or new.attributes.get("preset_mode") != "temporary"
                or _scheduled(new) == 20):
            return
        if len(self.tasks) >= _MAX_PENDING:
            _LOGGER.error("Cannot process possible HR92 reset for %s: too many pending alerts", new.entity_id)
            return
        task = self.hass.async_create_task(self._handle(new, source))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _notify(self, title, message, notification_id):
        for target in self.targets:
            try:
                await send_notification(self.hass, target, title, message, notification_id)
            except (HomeAssistantError, OSError, TimeoutError, ValueError) as err:
                _LOGGER.error("Cannot send HR92 reset notification to %s: %s", target, err)

    async def _handle(self, state, source):
        name = state.attributes.get("friendly_name") or state.entity_id
        scheduled = _scheduled(state)
        notification_id = f"{DOMAIN}_hr92_{source.id}_{state.context.id}"
        title = f"Possible Evohome HR92 reset: {name}"
        schedule_text = (
            f" while scheduled for {scheduled:g}°C" if scheduled is not None
            else "; the scheduled temperature is unavailable"
        )
        if self.auto_restore and scheduled is not None:
            action_text = "The zone will be checked before attempting to restore its schedule."
        elif self.auto_restore:
            action_text = "No restoration will be attempted without the scheduled temperature."
        else:
            action_text = "Notification only: no heating settings were changed."
        message = (
            f"{name} changed to a 20°C temporary override{schedule_text}. "
            "This could be an intentional physical adjustment or a possible HR92 reset. "
            f"{action_text}"
        )
        notify = self._notify(title, message, notification_id)
        if self.auto_restore and scheduled is not None:
            _, result = await asyncio.gather(notify, self._restore(state, scheduled, name))
            await self._notify(f"Evohome HR92 reset: {name}", result, notification_id)
        else:
            await notify

    async def _restore(self, original, scheduled, name):
        await asyncio.sleep(_SAFETY_SECONDS)
        current = self.hass.states.get(original.entity_id)
        if (not _available(current) or current.context.id != original.context.id
                or current.attributes.get("preset_mode") != "temporary"
                or self._temperature(current) != 20
                or _scheduled(current) != scheduled or scheduled == 20):
            return "No restoration was attempted because the zone or its schedule changed or became unavailable."

        waiter = asyncio.Event()
        waiters = self.waiters.setdefault(original.entity_id, set())
        waiters.add(waiter)
        try:
            try:
                await self.hass.services.async_call(
                    "climate", "set_preset_mode",
                    {"entity_id": original.entity_id, "preset_mode": "none"}, blocking=True,
                )
            except (HomeAssistantError, OSError, TimeoutError) as err:
                _LOGGER.error("Cannot restore schedule for %s: %s", original.entity_id, err)
                result = "The restoration request failed. Check the logs and Evohome controller."
            else:
                current = self.hass.states.get(original.entity_id)
                if _available(current) and current.attributes.get("preset_mode") == "none":
                    waiter.set()
                try:
                    await asyncio.wait_for(waiter.wait(), timeout=_VERIFY_SECONDS)
                except TimeoutError:
                    result = "The restoration could not be verified. Check the logs and Evohome controller."
                else:
                    result = f"Home Assistant reports that {name} is following its schedule."
        finally:
            waiters.discard(waiter)
            if not waiters:
                del self.waiters[original.entity_id]
        return result
