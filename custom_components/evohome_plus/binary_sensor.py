"""Expose estimated heat calls for Evohome zones."""

import logging

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er

from . import zone as zone_helpers
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, entry, async_add_entities):
    registry = er.async_get(hass)
    missing_sources = set()

    def source_key(entity_id, zone_id):
        source = registry.async_get(entity_id)
        if source is None:
            if entity_id not in missing_sources:
                _LOGGER.warning("Cannot create heat-call sensor: %s is not in the entity registry", entity_id)
                missing_sources.add(entity_id)
            return None
        missing_sources.discard(entity_id)
        return f"registry_{source.id}"

    def create_sensor(hass, entity_id, zone_id):
        key = source_key(entity_id, zone_id)
        unique_id = f"zone_{key}_heat_call"
        legacy_id = registry.async_get_entity_id(
            "binary_sensor", DOMAIN, f"zone_{zone_id}_heat_call"
        )
        if legacy_id and not registry.async_get_entity_id("binary_sensor", DOMAIN, unique_id):
            registry.async_update_entity(legacy_id, new_unique_id=unique_id)
        return ZoneHeatCallSensor(hass, entity_id, unique_id)

    zone_helpers.async_setup_zones(hass, entry, async_add_entities, create_sensor, source_key)
    def create_battery_sensor(hass, entity_id, zone_id):
        key = source_key(entity_id, zone_id)
        return ZoneBatterySensor(hass, entity_id, f"zone_{key}_low_battery")

    zone_helpers.async_setup_zones(
        hass, entry, async_add_entities, create_battery_sensor, source_key
    )


class ZoneHeatCallSensor(BinarySensorEntity):
    """Compare a zone's current temperature with its target temperature."""

    _attr_device_class = BinarySensorDeviceClass.HEAT
    _attr_should_poll = False

    def __init__(self, hass, entity_id, unique_id):
        self.hass = hass
        self.source_entity_id = entity_id
        self._attr_unique_id = unique_id
        self._added = False

    @property
    def name(self):
        state = self.hass.states.get(self.source_entity_id)
        zone_name = state.attributes.get("friendly_name") if state else None
        return f"{zone_name or self.source_entity_id} call for heat ({self.source_entity_id})"

    @property
    def extra_state_attributes(self):
        return {"source_entity_id": self.source_entity_id}

    @property
    def available(self):
        state = self.hass.states.get(self.source_entity_id)
        return state is not None and state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)

    @property
    def is_on(self):
        state = self.hass.states.get(self.source_entity_id)
        if not self.available or state is None:
            return None
        current = zone_helpers.zone_temperature(state, self.source_entity_id, "current_temperature")
        target = zone_helpers.zone_temperature(state, self.source_entity_id, "temperature")
        if current is None or target is None:
            return None
        return current < target

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self._added = True

    @callback
    def update_from_source(self):
        if self._added:
            self.async_write_ha_state()


class ZoneBatterySensor(ZoneHeatCallSensor):
    """Expose the battery faults reported for a zone."""

    _attr_device_class = BinarySensorDeviceClass.BATTERY

    @property
    def name(self):
        state = self.hass.states.get(self.source_entity_id)
        zone_name = state.attributes.get("friendly_name") if state else None
        return f"{zone_name or self.source_entity_id} low battery"

    @property
    def extra_state_attributes(self):
        faults = zone_helpers.low_battery_faults(self.hass.states.get(self.source_entity_id))
        return {
            "source_entity_id": self.source_entity_id,
            "evohome_plus_low_battery": True,
            "fault_types": faults,
        }

    @property
    def is_on(self):
        faults = zone_helpers.low_battery_faults(self.hass.states.get(self.source_entity_id))
        return None if faults is None else bool(faults)
