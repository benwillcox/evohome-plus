"""Expose estimated heat calls for Evohome zones."""

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import callback

from . import zone as zone_helpers


async def async_setup_entry(hass, entry, async_add_entities):
    zone_helpers.async_setup_zones(hass, entry, async_add_entities, ZoneHeatCallSensor)


class ZoneHeatCallSensor(BinarySensorEntity):
    """Compare a zone's current temperature with its target temperature."""

    _attr_device_class = BinarySensorDeviceClass.HEAT
    _attr_should_poll = False

    def __init__(self, hass, entity_id, zone_id):
        self.hass = hass
        self.source_entity_id = entity_id
        self._attr_unique_id = f"zone_{zone_id}_heat_call"
        self._added = False

    @property
    def name(self):
        state = self.hass.states.get(self.source_entity_id)
        zone_name = state.attributes.get("friendly_name") if state else None
        return f"{zone_name or self.source_entity_id} call for heat"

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
