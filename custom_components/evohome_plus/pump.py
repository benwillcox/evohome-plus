"""Control independent hot-water circulation pump cycles."""

import asyncio
import logging
from collections.abc import Mapping
from datetime import time, timedelta

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_change,
)
from homeassistant.util import dt as dt_util

_LOGGER = logging.getLogger(__name__)
_SYSTEM_MODES = {"auto", "autowitheco", "autowithreset", "dayoff", "custom", "heatingoff"}


def _status(state, key):
    if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        return None
    status = state.attributes.get("status")
    if not isinstance(status, Mapping):
        return None
    value = status.get(key)
    return value if isinstance(value, Mapping) else None


def pump_eligible(hot_water, controller):
    """Require a known effective DHW on state and a known non-away system mode."""
    water_status = _status(hot_water, "state_status")
    system_status = _status(controller, "system_mode_status")
    if water_status is None or system_status is None:
        return False
    water = water_status.get("state")
    mode = system_status.get("mode")
    if not isinstance(water, str) or not isinstance(mode, str):
        return False
    return water.lower() == "on" and mode.lower().replace("_", "") in _SYSTEM_MODES


def _window_times(config):
    try:
        start = time.fromisoformat(config["window_start"])
        end = time.fromisoformat(config["window_end"])
    except (KeyError, TypeError, ValueError):
        return False
    if (start.tzinfo is not None or end.tzinfo is not None or start == end
            or start.second or end.second or start.microsecond or end.microsecond):
        return False
    return start, end


def within_window(config, hot_water, now):
    """Apply the optional daily window, except for an explicit on override."""
    mode = config.get("schedule_mode", "hot_water")
    if mode == "hot_water":
        return True
    if mode != "custom" or not (times := _window_times(config)):
        return False
    water_status = _status(hot_water, "state_status")
    water_mode = water_status.get("mode") if water_status else None
    if isinstance(water_mode, str) and water_mode.lower().replace("_", "") in (
        "temporaryoverride", "permanentoverride",
    ):
        return True
    start, end = times
    current = now.time()
    return start <= current < end if start < end else current >= start or current < end


class CirculationPump:
    """Run one relay on a start-to-start interval while DHW is enabled."""

    def __init__(self, hass, config):
        self.hass = hass
        self.config = config
        self._lock = asyncio.Lock()
        self._cancel_timer = None
        self._cancel_listener = None
        self._cancel_clock = None
        self._running = False
        self._next_start = None
        self._end = None
        self._closed = False
        self._error = False
        self._last_command = None
        self._last_error = None
        self._last_error_command = None
        self._last_reconciled = None
        self._next_action = None
        self.update_status = None
        mode = config.get("schedule_mode", "hot_water")
        if mode not in ("hot_water", "custom") or (mode == "custom" and not _window_times(config)):
            _LOGGER.error("Circulation pump %s has an invalid operating window", config["name"])

    @property
    def status(self):
        if self._error:
            return "switch_error"
        if not self.config["enabled"]:
            return "disabled"
        hot_water = self.hass.states.get(self.config["water_heater"])
        controller = self.hass.states.get(self.config["controller"])
        water_status = _status(hot_water, "state_status")
        system_status = _status(controller, "system_mode_status")
        if water_status is None or system_status is None:
            return "source_unavailable"
        mode = system_status.get("mode")
        if not isinstance(mode, str):
            return "unknown"
        mode = mode.lower().replace("_", "")
        if mode == "away":
            return "away"
        if mode not in _SYSTEM_MODES:
            return "unknown"
        water = water_status.get("state")
        if not isinstance(water, str) or water.lower() not in ("on", "off"):
            return "unknown"
        if water.lower() == "off":
            return "hot_water_off"
        if not within_window(self.config, hot_water, dt_util.now()):
            return "outside_schedule"
        relay = self.hass.states.get(self.config["relay"])
        if relay is None or relay.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return "relay_unavailable"
        return "running" if self._running else "waiting"

    @property
    def diagnostics(self):
        """Report the inputs and commands used to make the current decision."""
        water = self.hass.states.get(self.config["water_heater"])
        controller = self.hass.states.get(self.config["controller"])
        relay = self.hass.states.get(self.config["relay"])
        water_status = _status(water, "state_status")
        system_status = _status(controller, "system_mode_status")
        return {
            "enabled": self.config["enabled"],
            "water_heater_state": water.state if water else None,
            "hot_water_state": water_status.get("state") if water_status else None,
            "hot_water_mode": water_status.get("mode") if water_status else None,
            "controller_state": controller.state if controller else None,
            "system_mode": system_status.get("mode") if system_status else None,
            "relay_state": relay.state if relay else None,
            "schedule_mode": self.config.get("schedule_mode", "hot_water"),
            "window_start": self.config.get("window_start"),
            "window_end": self.config.get("window_end"),
            "run_minutes": self.config["run_minutes"],
            "interval_minutes": self.config["interval_minutes"],
            "last_command": self._last_command,
            "last_error": self._last_error,
            "last_error_command": self._last_error_command,
            "last_reconciled": self._last_reconciled.isoformat() if self._last_reconciled else None,
            "next_action": self._next_action.isoformat() if self._next_action else None,
        }

    async def async_start(self):
        self._cancel_listener = async_track_state_change_event(
            self.hass,
            [self.config["water_heater"], self.config["controller"], self.config["relay"]],
            self._changed,
        )
        if self.config.get("schedule_mode", "hot_water") == "custom":
            self._cancel_clock = async_track_time_change(self.hass, self._changed, second=0)
        await self._reconcile()

    @callback
    def _changed(self, event):
        self.hass.async_create_task(self._reconcile())

    @callback
    def _timer_fired(self, now):
        self._cancel_timer = None
        self._next_action = None
        self.hass.async_create_task(self._reconcile())

    def _schedule(self, seconds):
        if self._cancel_timer is not None:
            self._cancel_timer()
        delay = max(0, seconds)
        self._next_action = dt_util.utcnow() + timedelta(seconds=delay)
        self._cancel_timer = async_call_later(self.hass, delay, self._timer_fired)

    async def _switch(self, on):
        self._last_command = "turn_on" if on else "turn_off"
        try:
            await self.hass.services.async_call(
                "switch", self._last_command,
                {"entity_id": self.config["relay"]}, blocking=True,
            )
        except HomeAssistantError as err:
            self._error = True
            self._last_error = str(err)
            self._last_error_command = self._last_command
            _LOGGER.error("Circulation pump %s could not turn %s %s: %s",
                          self.config["name"], self.config["relay"], "on" if on else "off", err)
            return False
        self._error = False
        self._last_error = None
        self._last_error_command = None
        return True

    async def _reconcile(self):
        try:
            await self._reconcile_locked()
        finally:
            self._last_reconciled = dt_util.utcnow()
            _LOGGER.debug("Circulation pump %s: %s; inputs: %s",
                          self.config["name"], self.status, self.diagnostics)
            if self.update_status is not None:
                self.update_status()

    async def _reconcile_locked(self):
        async with self._lock:
            if self._closed:
                return
            if self._cancel_timer is not None:
                self._cancel_timer()
                self._cancel_timer = None
                self._next_action = None
            now = asyncio.get_running_loop().time()
            relay = self.hass.states.get(self.config["relay"])
            hot_water = self.hass.states.get(self.config["water_heater"])
            eligible = self.config["enabled"] and pump_eligible(
                hot_water,
                self.hass.states.get(self.config["controller"]),
            ) and within_window(self.config, hot_water, dt_util.now())
            relay_available = relay is not None and relay.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
            if not eligible or not relay_available:
                self._next_start = None
                if self._running or relay is None or relay.state != "off":
                    if not await self._switch(False):
                        if self._running:
                            self._end = 0
                        self._schedule(30)
                        return
                self._running = False
                self._end = None
                if not relay_available:
                    self._schedule(30)
                return
            if self._running and now >= self._end:
                if not await self._switch(False):
                    self._schedule(30)
                    return
                self._running = False
            if not self._running and (self._next_start is None or now >= self._next_start):
                self._running = True
                self._end = 0
                if not await self._switch(True):
                    on_error = self._last_error
                    if await self._switch(False):
                        self._running = False
                    self._error = True
                    if self._last_error is None:
                        self._last_error = on_error
                        self._last_error_command = "turn_on"
                    self._schedule(30)
                    return
                now = asyncio.get_running_loop().time()
                self._end = now + self.config["run_minutes"] * 60
                self._next_start = now + self.config["interval_minutes"] * 60
            elif not self._running and relay.state != "off":
                if not await self._switch(False):
                    self._schedule(30)
                    return
            self._schedule((self._end if self._running else self._next_start) - now)

    async def async_stop(self):
        if self._cancel_listener is not None:
            self._cancel_listener()
        if self._cancel_clock is not None:
            self._cancel_clock()
        async with self._lock:
            self._closed = True
            if self._cancel_timer is not None:
                self._cancel_timer()
                self._cancel_timer = None
                self._next_action = None
            relay = self.hass.states.get(self.config["relay"])
            if self._running or relay is None or relay.state != "off":
                await self._switch(False)
