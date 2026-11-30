"""Expose the configured off temperature to dashboard cards."""

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import UnitOfTemperature

from .const import DEFAULT_OFF_TEMPERATURE, OFF_TEMPERATURE


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([OffTemperatureSensor(entry)])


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
