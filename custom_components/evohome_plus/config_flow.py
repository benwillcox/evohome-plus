"""UI setup for Evohome Plus."""

from homeassistant import config_entries
from homeassistant.helpers import selector
import voluptuous as vol

from .const import DEFAULT_OFF_TEMPERATURE, OFF_TEMPERATURE


def _temperature(value):
    value = vol.Coerce(float)(value)
    if not 5 <= value <= 10 or not (value * 2).is_integer():
        raise vol.Invalid("Temperature must be between 5 and 10 in 0.5 degree steps")
    return value


class EvohomePlusConfigFlow(config_entries.ConfigFlow, domain="evohome_plus"):
    """Create one configuration entry without requesting additional credentials."""

    VERSION = 1

    @staticmethod
    def async_get_options_flow(config_entry):
        return EvohomePlusOptionsFlow(config_entry)

    async def async_step_user(self, user_input=None):
        """Confirm the integration setup."""
        if self._async_current_entries():
            return self.async_abort(reason="already_configured")
        if user_input is not None:
            return self.async_create_entry(title="Evohome Plus", data={})
        return self.async_show_form(step_id="user")


class EvohomePlusOptionsFlow(config_entries.OptionsFlow):
    def __init__(self, config_entry):
        self._entry = config_entry

    async def async_step_init(self, user_input=None):
        errors = {}
        if user_input is not None:
            try:
                temperature = _temperature(user_input[OFF_TEMPERATURE])
            except (vol.Invalid, TypeError, ValueError):
                errors["base"] = "invalid_temperature"
            else:
                return self.async_create_entry(
                    title="", data={OFF_TEMPERATURE: temperature}
                )
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({
                vol.Required(
                    OFF_TEMPERATURE,
                    default=self._entry.options.get(
                        OFF_TEMPERATURE, DEFAULT_OFF_TEMPERATURE
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=5, max=10, step=0.5, mode=selector.NumberSelectorMode.BOX,
                        unit_of_measurement="°C",
                    )
                )
            }),
            errors=errors,
        )
