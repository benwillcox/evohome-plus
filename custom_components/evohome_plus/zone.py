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
