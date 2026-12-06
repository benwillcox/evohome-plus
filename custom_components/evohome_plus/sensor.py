"""Expose the off setting and current Evohome zone temperatures."""

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN, UnitOfTemperature
from homeassistant.core import callback

from .const import DEFAULT_OFF_TEMPERATURE, DOMAIN, OFF_TEMPERATURE
from . import zone as zone_helpers


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([OffTemperatureSensor(entry)])
    zone_helpers.async_setup_zones(hass, entry, async_add_entities, ZoneTemperatureSensor)
    pumps = hass.data.get(DOMAIN, {}).get("pumps", {})
    async_add_entities([CirculationPumpStatusSensor(key, pump) for key, pump in pumps.items()])


class CirculationPumpStatusSensor(SensorEntity):
    """Expose why a configured circulation pump is running or idle."""

    _attr_should_poll = False
    _attr_icon = "mdi:pump"

    def __init__(self, key, pump):
        self._pump = pump
        self._attr_unique_id = f"circulation_pump_{key}_status"
        self._attr_name = f"{pump.config['name']} circulation pump status"

    @property
    def native_value(self):
        return self._pump.status

    @property
    def extra_state_attributes(self):
        return {
            "pump_relay": self._pump.config["relay"],
            "water_heater": self._pump.config["water_heater"],
            "controller": self._pump.config["controller"],
            **self._pump.diagnostics,
        }

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self._pump.update_status = self.async_write_ha_state

    async def async_will_remove_from_hass(self):
        self._pump.update_status = None
        await super().async_will_remove_from_hass()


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
        return zone_helpers.zone_temperature(state, self.source_entity_id, "current_temperature")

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
