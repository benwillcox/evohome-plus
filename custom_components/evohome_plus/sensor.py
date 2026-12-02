"""Expose the off setting and current Evohome zone temperatures."""

import logging
import math
from collections.abc import Mapping

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN, UnitOfTemperature
from homeassistant.core import callback
from homeassistant.helpers.event import TrackStates, async_track_state_change_filtered

from .const import DEFAULT_OFF_TEMPERATURE, OFF_TEMPERATURE

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, entry, async_add_entities):
    sensors = {}

    @callback
    def update_zone(state):
        if state is None:
            return
        status = state.attributes.get("status")
        if not isinstance(status, Mapping) or not status.get("zone_id"):
            return
        zone_id = str(status["zone_id"])
        if zone_id in sensors:
            sensor = sensors[zone_id]
            if sensor.source_entity_id != state.entity_id:
                if hass.states.get(sensor.source_entity_id) is not None:
                    return
                sensor.source_entity_id = state.entity_id
            return
        sensor = ZoneTemperatureSensor(hass, state.entity_id, zone_id)
        sensors[zone_id] = sensor
        async_add_entities([sensor])

    @callback
    def climate_changed(event):
        state = event.data["new_state"]
        entity_id = event.data["entity_id"]
        update_zone(state)
        for sensor in sensors.values():
            if sensor.source_entity_id == entity_id:
                sensor.update_from_source()

    tracker = async_track_state_change_filtered(
        hass,
        TrackStates(all_states=False, entities=set(), domains={"climate"}),
        climate_changed,
    )
    entry.async_on_unload(tracker.async_remove)
    async_add_entities([OffTemperatureSensor(entry)])
    for state in hass.states.async_all("climate"):
        update_zone(state)


class ZoneTemperatureSensor(SensorEntity):
    """Mirror a zone's current temperature without additional cloud requests."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_should_poll = False

    def __init__(self, hass, entity_id, zone_id):
        self.hass = hass
        self.source_entity_id = entity_id
        self._attr_unique_id = f"zone_{zone_id}_temperature"
        self._added = False

    @property
    def name(self):
        state = self.hass.states.get(self.source_entity_id)
        zone_name = state.attributes.get("friendly_name") if state else None
        return f"{zone_name or self.source_entity_id} temperature"

    @property
    def available(self):
        state = self.hass.states.get(self.source_entity_id)
        return state is not None and state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)

    @property
    def native_unit_of_measurement(self):
        state = self.hass.states.get(self.source_entity_id)
        if state and state.attributes.get("temperature_unit"):
            return state.attributes["temperature_unit"]
        return self.hass.config.units.temperature_unit

    @property
    def native_value(self):
        state = self.hass.states.get(self.source_entity_id)
        if not self.available or state is None:
            return None
        value = state.attributes.get("current_temperature")
        if value is None:
            return None
        try:
            temperature = float(value)
        except (TypeError, ValueError):
            _LOGGER.warning("Invalid current temperature for %s: %r", self.source_entity_id, value)
            return None
        if not math.isfinite(temperature):
            _LOGGER.warning("Invalid current temperature for %s: %r", self.source_entity_id, value)
            return None
        return temperature

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self._added = True

    @callback
    def update_from_source(self):
        if self._added:
            self.async_write_ha_state()


class OffTemperatureSensor(SensorEntity):
    _attr_name = "Evohome Plus off temperature"
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS

    def __init__(self, entry):
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_{OFF_TEMPERATURE}"

    @property
    def native_value(self):
        return self._entry.options.get(OFF_TEMPERATURE, DEFAULT_OFF_TEMPERATURE)

    @property
    def extra_state_attributes(self):
        return {
            "evohome_plus_setting": OFF_TEMPERATURE,
            "temperature_celsius": self.native_value,
        }

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(self._entry.add_update_listener(self._options_updated))

    async def _options_updated(self, hass, entry):
        self.async_write_ha_state()
