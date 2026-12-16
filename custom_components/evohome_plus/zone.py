"""Shared discovery and temperature validation for Evohome zones."""

import logging
import math
from collections.abc import Mapping

from homeassistant.core import callback
from homeassistant.helpers.event import TrackStates, async_track_state_change_filtered

_LOGGER = logging.getLogger(__name__)


def async_setup_zones(hass, entry, async_add_entities, entity_type, source_key=None):
    """Create and update one entity per recognised climate zone."""
    entities = {}

    @callback
    def update_zone(state):
        if state is None:
            return
        status = state.attributes.get("status")
        if not isinstance(status, Mapping) or not status.get("zone_id"):
            return
        zone_id = str(status["zone_id"])
        key = source_key(state.entity_id, zone_id) if source_key else zone_id
        if key is None:
            return
        if key in entities:
            entity = entities[key]
            if entity.source_entity_id != state.entity_id:
                if hass.states.get(entity.source_entity_id) is not None:
                    return
                entity.source_entity_id = state.entity_id
            return
        entity = entity_type(hass, state.entity_id, zone_id)
        entities[key] = entity
        async_add_entities([entity])

    @callback
    def climate_changed(event):
        state = event.data["new_state"]
        entity_id = event.data["entity_id"]
        update_zone(state)
        for entity in entities.values():
            if entity.source_entity_id == entity_id:
                entity.update_from_source()

    tracker = async_track_state_change_filtered(
        hass,
        TrackStates(all_states=False, entities=set(), domains={"climate"}),
        climate_changed,
    )
    entry.async_on_unload(tracker.async_remove)
    for state in hass.states.async_all("climate"):
        update_zone(state)


def zone_temperature(state, entity_id, attribute):
    """Read a finite temperature, preserving unknown values."""
    value = state.attributes.get(attribute)
    if value is None:
        return None
    try:
        temperature = float(value)
    except (TypeError, ValueError):
        _LOGGER.warning("Invalid %s for %s: %r", attribute, entity_id, value)
        return None
    if not math.isfinite(temperature):
        _LOGGER.warning("Invalid %s for %s: %r", attribute, entity_id, value)
        return None
    return temperature


def active_faults(state):
    """Return reported fault types, or None when fault data is unknown."""
    if state is None or state.state in ("unknown", "unavailable"):
        return None
    status = state.attributes.get("status")
    if not isinstance(status, Mapping):
        return None
    fault_lists = [
        status[key] for key in (
            "active_faults", "activeFaults", "activeSystemFaults", "active_system_faults"
        ) if key in status
    ]
    if not fault_lists:
        return None
    result = []
    for faults in fault_lists:
        if not isinstance(faults, (list, tuple)):
            return None
        for fault in faults:
            if not isinstance(fault, Mapping):
                return None
            fault_type = fault.get("faultType", fault.get("fault_type"))
            if not isinstance(fault_type, str) or not fault_type.strip():
                return None
            result.append(fault_type)
    return result


def low_battery_faults(state):
    """Return low-battery faults, or None when the fault data is unknown."""
    faults = active_faults(state)
    if faults is None:
        return None
    return [fault for fault in faults if "lowbattery" in fault.replace("_", "").lower()]
