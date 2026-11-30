"""Focused tests for Evohome Plus registration without a Home Assistant install."""

import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch


INTEGRATION = Path(__file__).resolve().parents[1] / "custom_components" / "evohome_plus"


def load_integration():
    """Load the integration with the Home Assistant interfaces it uses stubbed."""
    voluptuous = types.ModuleType("voluptuous")
    voluptuous.Required = lambda value: value
    voluptuous.Optional = lambda value: value
    voluptuous.Any = lambda *values: values
    voluptuous.ALLOW_EXTRA = object()
    voluptuous.Schema = lambda value, **kwargs: value

    homeassistant = types.ModuleType("homeassistant")
    config_entries = types.ModuleType("homeassistant.config_entries")
    config_entries.ConfigEntry = object
    core = types.ModuleType("homeassistant.core")
    core.HomeAssistant = object
    core.ServiceCall = object
    core.ServiceResponse = dict
    core.SupportsResponse = types.SimpleNamespace(ONLY="only")
    exceptions = types.ModuleType("homeassistant.exceptions")
    exceptions.HomeAssistantError = type("HomeAssistantError", (Exception,), {})
    helpers = types.ModuleType("homeassistant.helpers")
    validation = types.ModuleType("homeassistant.helpers.config_validation")
    validation.entity_id = str
    typing = types.ModuleType("homeassistant.helpers.typing")
    typing.ConfigType = dict
    modules = {
        "voluptuous": voluptuous,
        "homeassistant": homeassistant,
        "homeassistant.config_entries": config_entries,
        "homeassistant.core": core,
        "homeassistant.exceptions": exceptions,
        "homeassistant.helpers": helpers,
        "homeassistant.helpers.config_validation": validation,
        "homeassistant.helpers.typing": typing,
    }
    spec = importlib.util.spec_from_file_location(
        "evohome_plus_test", INTEGRATION / "__init__.py",
        submodule_search_locations=[str(INTEGRATION)],
    )
    module = importlib.util.module_from_spec(spec)
    modules["evohome_plus_test"] = module
    with patch.dict(sys.modules, modules):
        spec.loader.exec_module(module)
    return module


class SetupTests(unittest.IsolatedAsyncioTestCase):
    async def test_yaml_registers_schedule_actions_once(self):
        integration = load_integration()
        hass = types.SimpleNamespace(
            data={},
            services=types.SimpleNamespace(async_register=Mock(), async_remove=Mock()),
            config_entries=types.SimpleNamespace(
                async_forward_entry_setups=unittest.mock.AsyncMock(),
                async_unload_platforms=unittest.mock.AsyncMock(return_value=True),
            ),
        )

        self.assertTrue(await integration.async_setup(hass, {"evohome_plus": None}))
        self.assertEqual(
            [call.args[:2] for call in hass.services.async_register.call_args_list],
            [("evohome_plus", "get_schedule"), ("evohome_plus", "set_schedule")],
        )
        await integration.async_setup_entry(hass, object())
        self.assertEqual(hass.services.async_register.call_count, 2)
        await integration.async_unload_entry(hass, object())
        hass.services.async_remove.assert_not_called()

    async def test_ui_entry_registers_unloads_and_reloads_services(self):
        integration = load_integration()
        hass = types.SimpleNamespace(
            data={},
            services=types.SimpleNamespace(async_register=Mock(), async_remove=Mock()),
            config_entries=types.SimpleNamespace(
                async_forward_entry_setups=unittest.mock.AsyncMock(),
                async_unload_platforms=unittest.mock.AsyncMock(return_value=True),
            ),
        )
        await integration.async_setup(hass, {})
        hass.services.async_register.assert_not_called()
        await integration.async_setup_entry(hass, object())
        self.assertEqual(hass.services.async_register.call_count, 2)
        await integration.async_unload_entry(hass, object())
        self.assertEqual(hass.services.async_remove.call_count, 2)
        await integration.async_setup_entry(hass, object())
        self.assertEqual(hass.services.async_register.call_count, 4)


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        self.integration = load_integration()
        self.days = {day: [{"time": "07:00", "temp": 20}] for day in self.integration.DAYS_OF_WEEK}

    def test_round_trip_heating_and_hot_water(self):
        integration = self.integration
        for is_dhw in (False, True):
            days = self.days if not is_dhw else {
                day: [{"time": "07:00", "state": "On"}]
                for day in integration.DAYS_OF_WEEK
            }
            sample = {"DailySchedules": [
                {"DayOfWeek": 0, "Switchpoints": [
                    {"TimeOfDay": "07:00:00", "DhwState" if is_dhw else "heatSetpoint": "On" if is_dhw else 20}
                ]}
            ]}
            payload = integration._build_native_payload(days, sample, is_dhw)
            self.assertEqual(integration._normalize_schedule(payload, is_dhw), days)

    def test_duplicate_times_after_snapping_are_rejected(self):
        self.days["Monday"].append({"time": "07:04", "temp": 21})
        with self.assertRaisesRegex(Exception, "duplicate switchpoint times"):
            self.integration._build_native_payload(self.days, {}, False)

    def test_invalid_values_and_incomplete_reads_are_rejected(self):
        for slot in ({"time": "25:00", "temp": 20}, {"time": "07:00"}, {"time": "07:00", "temp": float("nan")}, {"time": "07:00", "temp": 20.25}):
            self.days["Monday"] = [slot]
            with self.assertRaises(Exception):
                self.integration._build_native_payload(self.days, {}, False)
        with self.assertRaisesRegex(Exception, "invalid number of switchpoints"):
            self.integration._normalize_schedule({}, False)


class FlowTests(unittest.IsolatedAsyncioTestCase):
    async def test_confirmation_and_duplicate_entry(self):
        class FakeFlow:
            def __init_subclass__(cls, **kwargs):
                super().__init_subclass__()

            def _async_current_entries(self):
                return self.entries

            def async_abort(self, **kwargs):
                return {"type": "abort", **kwargs}

            def async_show_form(self, **kwargs):
                return {"type": "form", **kwargs}

            def async_create_entry(self, **kwargs):
                return {"type": "create_entry", **kwargs}

        class FakeOptionsFlow(FakeFlow):
            pass

        voluptuous = types.ModuleType("voluptuous")
        voluptuous.Invalid = ValueError
        voluptuous.Coerce = lambda fn: fn
        voluptuous.Required = lambda key, **kwargs: key
        voluptuous.Schema = lambda value: value
        module = types.ModuleType("homeassistant")
        module.config_entries = types.SimpleNamespace(ConfigFlow=FakeFlow, OptionsFlow=FakeOptionsFlow)
        helpers = types.ModuleType("homeassistant.helpers")
        helpers.selector = types.SimpleNamespace(
            NumberSelector=lambda config: config,
            NumberSelectorConfig=lambda **kwargs: kwargs,
            NumberSelectorMode=types.SimpleNamespace(BOX="box"),
        )
        package = types.ModuleType("evohome_plus_flow_test")
        package.__path__ = [str(INTEGRATION)]
        spec = importlib.util.spec_from_file_location("evohome_plus_flow_test.config_flow", INTEGRATION / "config_flow.py")
        flow_module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {
            "homeassistant": module, "homeassistant.helpers": helpers, "voluptuous": voluptuous,
            "evohome_plus_flow_test": package,
        }):
            spec.loader.exec_module(flow_module)
        flow = flow_module.EvohomePlusConfigFlow()
        flow.entries = []
        self.assertEqual((await flow.async_step_user())["type"], "form")
        self.assertEqual((await flow.async_step_user({}))["type"], "create_entry")
        flow.entries = [object()]
        self.assertEqual((await flow.async_step_user())["reason"], "already_configured")
        options = flow.async_get_options_flow(types.SimpleNamespace(options={}))
        form = await options.async_step_init()
        self.assertEqual(form["data_schema"]["off_temperature"]["step"], 0.5)
        self.assertEqual(form["data_schema"]["off_temperature"]["min"], 5)
        self.assertEqual(form["data_schema"]["off_temperature"]["max"], 10)
        for value in (4, 10.5, 7.1, float("nan")):
            self.assertEqual(
                (await options.async_step_init({"off_temperature": value}))["errors"]["base"],
                "invalid_temperature",
            )
        self.assertEqual((await options.async_step_init({"off_temperature": 10}))["data"]["off_temperature"], 10)


class OffTemperatureTests(unittest.IsolatedAsyncioTestCase):
    async def test_sensor_reflects_options_and_notifies_on_update(self):
        class SensorEntity:
            async def async_added_to_hass(self):
                pass

            def async_on_remove(self, remove):
                self.remove = remove

            def async_write_ha_state(self):
                self.writes += 1

        sensor = types.ModuleType("homeassistant.components.sensor")
        sensor.SensorEntity = SensorEntity
        const = types.ModuleType("homeassistant.const")
        const.UnitOfTemperature = types.SimpleNamespace(CELSIUS="°C")
        package = types.ModuleType("evohome_plus_sensor_test")
        package.__path__ = [str(INTEGRATION)]
        spec = importlib.util.spec_from_file_location(
            "evohome_plus_sensor_test.sensor", INTEGRATION / "sensor.py"
        )
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {
            "homeassistant": types.ModuleType("homeassistant"),
            "homeassistant.components": types.ModuleType("homeassistant.components"),
            "homeassistant.components.sensor": sensor,
            "homeassistant.const": const,
            "evohome_plus_sensor_test": package,
        }):
            spec.loader.exec_module(module)
        entry = types.SimpleNamespace(entry_id="test", options={}, add_update_listener=Mock())
        entity = module.OffTemperatureSensor(entry)
        entity.writes = 0
        await entity.async_added_to_hass()
        self.assertEqual(entity.native_value, 5)
        entry.options = {"off_temperature": 10}
        await entry.add_update_listener.call_args.args[0](None, entry)
        self.assertEqual(entity.native_value, 10)
        self.assertEqual(entity.extra_state_attributes["temperature_celsius"], 10)
        self.assertEqual(entity.writes, 1)


if __name__ == "__main__":
    unittest.main()
