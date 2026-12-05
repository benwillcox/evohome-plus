"""UI setup for Evohome Plus."""

from uuid import uuid4

from homeassistant import config_entries
from homeassistant.helpers import selector
import voluptuous as vol

from .const import DEFAULT_OFF_TEMPERATURE, OFF_TEMPERATURE, PUMPS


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
        self._selected = None

    async def async_step_init(self, user_input=None):
        steps = ["off_temperature", "add_pump"]
        if self._entry.options.get(PUMPS):
            steps.extend(["edit_pump", "remove_pump"])
        return self.async_show_menu(step_id="init", menu_options=steps)

    def _save(self, **updates):
        return self.async_create_entry(title="", data={**self._entry.options, **updates})

    async def async_step_off_temperature(self, user_input=None):
        errors = {}
        if user_input is not None:
            try:
                temperature = _temperature(user_input[OFF_TEMPERATURE])
            except (vol.Invalid, TypeError, ValueError):
                errors["base"] = "invalid_temperature"
            else:
                return self._save(**{OFF_TEMPERATURE: temperature})
        return self.async_show_form(
            step_id="off_temperature",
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

    async def async_step_add_pump(self, user_input=None):
        self._selected = None
        return await self.async_step_pump(user_input)

    async def _select_pump(self, step_id, user_input):
        pumps = self._entry.options.get(PUMPS, {})
        if user_input is not None:
            if user_input.get("pump") not in pumps:
                return self.async_show_form(
                    step_id=step_id, data_schema=self._pump_selection(pumps),
                    errors={"base": "pump_not_found"},
                )
            self._selected = user_input["pump"]
            if step_id == "edit_pump":
                return await self.async_step_pump()
            return await self.async_step_confirm_remove()
        return self.async_show_form(step_id=step_id, data_schema=self._pump_selection(pumps))

    def _pump_selection(self, pumps):
        return vol.Schema({
            vol.Required("pump"): selector.SelectSelector(selector.SelectSelectorConfig(
                options=[{"value": key, "label": pump["name"]} for key, pump in pumps.items()]
            ))
        })

    async def async_step_edit_pump(self, user_input=None):
        return await self._select_pump("edit_pump", user_input)

    async def async_step_remove_pump(self, user_input=None):
        return await self._select_pump("remove_pump", user_input)

    async def async_step_confirm_remove(self, user_input=None):
        if user_input is not None:
            pumps = dict(self._entry.options.get(PUMPS, {}))
            pumps.pop(self._selected)
            return self._save(**{PUMPS: pumps})
        return self.async_show_form(step_id="confirm_remove", data_schema=vol.Schema({}))

    async def async_step_pump(self, user_input=None):
        pumps = dict(self._entry.options.get(PUMPS, {}))
        existing = pumps.get(self._selected, {})
        errors = {}
        if user_input is not None:
            try:
                run = float(user_input["run_minutes"])
                interval = float(user_input["interval_minutes"])
                if not (run.is_integer() and interval.is_integer() and 1 <= run < interval <= 1440):
                    raise ValueError
                if not user_input["name"].strip():
                    raise ValueError
                if not isinstance(user_input["enabled"], bool):
                    raise ValueError
                for key, domain in (("water_heater", "water_heater."), ("controller", "climate."), ("relay", "switch.")):
                    if not user_input[key].startswith(domain):
                        raise ValueError
            except (KeyError, TypeError, ValueError):
                errors["base"] = "invalid_pump"
            else:
                if any(pump["relay"] == user_input["relay"] for key, pump in pumps.items()
                       if key != self._selected):
                    errors["base"] = "duplicate_relay"
                else:
                    pumps[self._selected or uuid4().hex] = {
                        **user_input, "name": user_input["name"].strip(),
                        "run_minutes": int(run), "interval_minutes": int(interval),
                    }
                    return self._save(**{PUMPS: pumps})
        values = {**existing, **(user_input or {})}
        number = lambda maximum: selector.NumberSelector(selector.NumberSelectorConfig(
            min=1, max=maximum, step=1, mode=selector.NumberSelectorMode.BOX,
            unit_of_measurement="min",
        ))
        schema = {
            vol.Required("name", default=values.get("name", "")): str,
            vol.Required("water_heater", **({"default": values["water_heater"]} if "water_heater" in values else {})):
                selector.EntitySelector(selector.EntitySelectorConfig(domain="water_heater")),
            vol.Required("controller", **({"default": values["controller"]} if "controller" in values else {})):
                selector.EntitySelector(selector.EntitySelectorConfig(domain="climate")),
            vol.Required("relay", **({"default": values["relay"]} if "relay" in values else {})):
                selector.EntitySelector(selector.EntitySelectorConfig(domain="switch")),
            vol.Required("run_minutes", default=values.get("run_minutes", 5)): number(1439),
            vol.Required("interval_minutes", default=values.get("interval_minutes", 60)): number(1440),
            vol.Required("enabled", default=values.get("enabled", True)): selector.BooleanSelector(),
        }
        return self.async_show_form(step_id="pump", data_schema=vol.Schema(schema), errors=errors)
