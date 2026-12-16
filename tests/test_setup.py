"""Focused tests for Evohome Plus registration without a Home Assistant install."""

import asyncio
from datetime import datetime, timezone
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch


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
    pump = types.ModuleType("evohome_plus_test.pump")
    pump.CirculationPump = Mock()
    modules["evohome_plus_test.pump"] = pump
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
    async def test_hr92_guard_starts_and_stops_with_entry(self):
        integration = load_integration()
        guard = types.SimpleNamespace(async_start=AsyncMock(), async_stop=AsyncMock())
        guard_module = types.ModuleType("evohome_plus_test.hr92_guard")
        guard_module.HR92ResetGuard = Mock(return_value=guard)
        entry = types.SimpleNamespace(
            options={"hr92_reset_guard": True}, entry_id="test",
            async_on_unload=Mock(), add_update_listener=Mock(),
        )
        hass = types.SimpleNamespace(
            data={}, services=types.SimpleNamespace(async_register=Mock(), async_remove=Mock()),
            config_entries=types.SimpleNamespace(
                async_forward_entry_setups=AsyncMock(), async_unload_platforms=AsyncMock(return_value=True),
            ),
        )
        await integration.async_setup(hass, {})
        with patch.dict(sys.modules, {"evohome_plus_test.hr92_guard": guard_module}):
            await integration.async_setup_entry(hass, entry)
        guard.async_start.assert_awaited_once()
        await integration.async_unload_entry(hass, entry)
        guard.async_stop.assert_awaited_once()

    async def test_pumps_start_reload_and_stop_with_entry(self):
        integration = load_integration()
        pump = types.SimpleNamespace(async_start=AsyncMock(), async_stop=AsyncMock())
        integration.CirculationPump.return_value = pump
        entry = types.SimpleNamespace(
            options={"circulation_pumps": {"abc": {"name": "Home"}}},
            entry_id="test", async_on_unload=Mock(), add_update_listener=Mock(),
        )
        hass = types.SimpleNamespace(
            data={}, services=types.SimpleNamespace(async_register=Mock(), async_remove=Mock()),
            config_entries=types.SimpleNamespace(
                async_forward_entry_setups=AsyncMock(), async_unload_platforms=AsyncMock(return_value=True),
                async_reload=AsyncMock(),
            ),
        )
        await integration.async_setup(hass, {})
        await integration.async_setup_entry(hass, entry)
        pump.async_start.assert_awaited_once()
        await entry.add_update_listener.call_args.args[0](hass, entry)
        hass.config_entries.async_reload.assert_awaited_once_with("test")
        await integration.async_unload_entry(hass, entry)
        pump.async_stop.assert_awaited_once()

    async def test_yaml_registers_schedule_actions_once(self):
        integration = load_integration()
        entry = types.SimpleNamespace(options={}, entry_id="test", async_on_unload=Mock(), add_update_listener=Mock())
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
        await integration.async_setup_entry(hass, entry)
        self.assertEqual(
            hass.config_entries.async_forward_entry_setups.call_args.args[1],
            ["sensor", "binary_sensor"],
        )
        self.assertEqual(hass.services.async_register.call_count, 2)
        await integration.async_unload_entry(hass, entry)
        self.assertEqual(
            hass.config_entries.async_unload_platforms.call_args.args[1],
            ["sensor", "binary_sensor"],
        )
        hass.services.async_remove.assert_not_called()

    async def test_ui_entry_registers_unloads_and_reloads_services(self):
        integration = load_integration()
        entry = types.SimpleNamespace(options={}, entry_id="test", async_on_unload=Mock(), add_update_listener=Mock())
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
        await integration.async_setup_entry(hass, entry)
        self.assertEqual(hass.services.async_register.call_count, 2)
        await integration.async_unload_entry(hass, entry)
        self.assertEqual(hass.services.async_remove.call_count, 2)
        await integration.async_setup_entry(hass, entry)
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

            def async_show_menu(self, **kwargs):
                return {"type": "menu", **kwargs}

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
        data_entry_flow = types.ModuleType("homeassistant.data_entry_flow")
        data_entry_flow.section = lambda schema, **kwargs: types.SimpleNamespace(schema=schema)
        helpers = types.ModuleType("homeassistant.helpers")
        helpers.selector = types.SimpleNamespace(
            NumberSelector=lambda config: config,
            NumberSelectorConfig=lambda **kwargs: kwargs,
            NumberSelectorMode=types.SimpleNamespace(BOX="box"),
            EntitySelector=lambda config: config,
            EntitySelectorConfig=lambda **kwargs: kwargs,
            BooleanSelector=lambda: bool,
            SelectSelector=lambda config: config,
            SelectSelectorConfig=lambda **kwargs: kwargs,
            TimeSelector=lambda: "time_selector",
        )
        package = types.ModuleType("evohome_plus_flow_test")
        package.__path__ = [str(INTEGRATION)]
        spec = importlib.util.spec_from_file_location("evohome_plus_flow_test.config_flow", INTEGRATION / "config_flow.py")
        flow_module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {
            "homeassistant": module, "homeassistant.helpers": helpers, "voluptuous": voluptuous,
            "homeassistant.data_entry_flow": data_entry_flow,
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
        self.assertEqual((await options.async_step_init({"off_temperature": 10, "action": "save"}))["data"]["off_temperature"], 10)

        options = flow.async_get_options_flow(types.SimpleNamespace(options={}))
        options.hass = types.SimpleNamespace(
            states=types.SimpleNamespace(async_all=lambda domain: [
                types.SimpleNamespace(entity_id="notify.tablet", attributes={"friendly_name": "Tablet"})
            ]),
            services=types.SimpleNamespace(async_services=lambda: {
                "notify": {"mobile_app_phone": object(), "send_message": object()}
            }),
        )
        form = await options.async_step_init()
        targets = form["data_schema"]["battery_notify_targets"]["options"]
        self.assertEqual([target["value"] for target in targets],
                         ["entity:notify.tablet", "service:mobile_app_phone"])
        result = await options.async_step_init({
            "off_temperature": 5, "action": "save",
            "battery_notify_targets": ["service:mobile_app_phone"],
            "battery_persistent_notification": True,
        })
        self.assertEqual(result["data"]["battery_notify_targets"], ["service:mobile_app_phone"])
        self.assertTrue(result["data"]["battery_persistent_notification"])
        invalid = await options.async_step_init({
            "off_temperature": 5, "action": "save",
            "battery_notify_targets": ["service:not_a_destination"],
        })
        self.assertEqual(invalid["errors"]["base"], "invalid_notification")
        guard_input = {"off_temperature": 5, "action": "save", "hr92_reset_guard": True}
        self.assertEqual((await options.async_step_init(guard_input))["errors"]["base"],
                         "guard_needs_notification")
        self.assertEqual((await options.async_step_init({
            "off_temperature": 5, "action": "save", "hr92_auto_restore": True,
        }))["errors"]["base"], "guard_disabled")
        result = await options.async_step_init({
            **guard_input, "hr92_auto_restore": True,
            "battery_notify_targets": ["service:mobile_app_phone"],
        })
        self.assertTrue(result["data"]["hr92_reset_guard"])
        self.assertTrue(result["data"]["hr92_auto_restore"])
        persistent_guard = flow.async_get_options_flow(types.SimpleNamespace(options={}))
        result = await persistent_guard.async_step_init({
            **guard_input, "battery_persistent_notification": True,
        })
        self.assertTrue(result["data"]["hr92_reset_guard"])
        self.assertFalse(result["data"]["hr92_auto_restore"])

        config = {"name": "Home", "water_heater": "water_heater.home", "controller": "climate.home",
                  "relay": "switch.pump", "run_minutes": 5, "interval_minutes": 60, "enabled": True}
        options = flow.async_get_options_flow(types.SimpleNamespace(options={"off_temperature": 5}))
        form = await options.async_step_init({"off_temperature": 7, "action": "add"})
        self.assertEqual(form["step_id"], "add_pump")
        self.assertLess(list(form["data_schema"]).index("controller"), list(form["data_schema"]).index("water_heater"))
        for invalid in ({**config, "interval_minutes": 5}, {**config, "run_minutes": 0}):
            self.assertEqual((await options.async_step_add_pump(invalid))["errors"]["base"], "invalid_pump")
        form = await options.async_step_add_pump(config)
        self.assertEqual(form["step_id"], "init")
        self.assertEqual(options._entry.options, {"off_temperature": 5})
        pumps = options._draft["circulation_pumps"]
        first_id = next(iter(pumps))
        self.assertEqual((await options.async_step_add_pump(config))["errors"]["base"], "duplicate_relay")
        second = {**config, "name": "Other", "water_heater": "water_heater.other", "relay": "switch.other"}
        form = await options.async_step_add_pump(second)
        pumps = options._draft["circulation_pumps"]
        self.assertEqual(len(pumps), 2)
        sections = options._sections()
        first_title, second_title = sections
        self.assertEqual(first_title, "Hot water circulation pump 1: Home")
        self.assertEqual(second_title, "Hot water circulation pump 2: Other")
        self.assertLess(
            list(form["data_schema"][first_title].schema).index("Evohome system controller"),
            list(form["data_schema"][first_title].schema).index("Evohome hot-water entity"),
        )
        def display(pump):
            return {label: pump.get(key, flow_module._PUMP_DEFAULTS.get(key))
                    for key, label in flow_module._PUMP_LABELS.items()}

        inputs = {
            "off_temperature": 7, first_title: {**display(config), "Run for (minutes)": 10},
            second_title: display(second), "action": "save",
        }
        duplicate = {**inputs, second_title: {**display(second), "Pump relay": "switch.pump"}}
        self.assertEqual((await options.async_step_init(duplicate))["errors"]["base"], "duplicate_relay")
        invalid = {**inputs, first_title: {**display(config), "Run for (minutes)": 60}}
        self.assertEqual((await options.async_step_init(invalid))["errors"]["base"], "invalid_pump")
        result = await options.async_step_init(inputs)
        self.assertEqual(result["data"]["circulation_pumps"][first_id]["run_minutes"], 10)
        self.assertEqual(len(result["data"]["circulation_pumps"]), 2)
        self.assertEqual(result["data"]["off_temperature"], 7)
        custom = {**config, "schedule_mode": "custom", "window_start": "22:00", "window_end": "06:00"}
        new_options = flow.async_get_options_flow(types.SimpleNamespace(options={}))
        await new_options.async_step_init({"off_temperature": 5, "action": "add"})
        self.assertEqual((await new_options.async_step_add_pump(custom))["step_id"], "init")
        self.assertEqual(next(iter(new_options._draft["circulation_pumps"].values()))["window_end"], "06:00:00")
        title = next(iter(new_options._sections()))
        custom_input = {"off_temperature": 5, title: display(custom), "action": "save"}
        custom_result = await new_options.async_step_init(custom_input)
        custom_pump = next(iter(custom_result["data"]["circulation_pumps"].values()))
        self.assertEqual((custom_pump["schedule_mode"], custom_pump["window_start"], custom_pump["window_end"]),
                         ("custom", "22:00:00", "06:00:00"))
        for invalid in (
            {**custom, "window_end": "22:00"},
            {**custom, "window_end": "25:00"},
            {**custom, "window_end": "06:00:30"},
        ):
            self.assertEqual((await new_options.async_step_add_pump(invalid))["errors"]["base"], "invalid_pump")
        self.assertEqual(options._entry.options, {"off_temperature": 5})

        saved = result["data"]
        options = flow.async_get_options_flow(types.SimpleNamespace(options=saved))
        titles = list(options._sections())
        removal = {
            "off_temperature": 7, titles[0]: display(config),
            titles[1]: display(second), "action": "remove",
        }
        select = await options.async_step_init(removal)
        self.assertEqual(select["step_id"], "remove_pump")
        self.assertEqual(len(select["data_schema"]["pump"]["options"]), 2)
        self.assertEqual(
            (await options.async_step_remove_pump({"pump": "missing"}))["errors"]["base"],
            "invalid_pump_selection",
        )
        confirm = await options.async_step_remove_pump({"pump": first_id})
        self.assertEqual(confirm["step_id"], "confirm_remove")
        self.assertEqual(confirm["description_placeholders"]["pumps"], "Home")
        self.assertEqual(len(saved["circulation_pumps"]), 2)
        result = await options.async_step_confirm_remove({})
        self.assertEqual(len(result["data"]["circulation_pumps"]), 1)
        self.assertEqual(result["data"]["off_temperature"], 7)
        options = flow.async_get_options_flow(types.SimpleNamespace(options={}))
        form = await options.async_step_init()
        self.assertEqual([item["value"] for item in form["data_schema"]["action"]["options"]], ["save", "add"])
        self.assertEqual(
            (await options.async_step_init({"off_temperature": 5, "action": "remove"}))["errors"]["base"],
            "invalid_action",
        )


def load_pump():
    core = types.ModuleType("homeassistant.core")
    core.callback = lambda func: func
    const = types.ModuleType("homeassistant.const")
    const.STATE_UNAVAILABLE = "unavailable"
    const.STATE_UNKNOWN = "unknown"
    exceptions = types.ModuleType("homeassistant.exceptions")
    exceptions.HomeAssistantError = type("HomeAssistantError", (Exception,), {})
    event = types.ModuleType("homeassistant.helpers.event")
    event.async_call_later = Mock(return_value=Mock())
    event.async_track_state_change_event = Mock(return_value=Mock())
    event.async_track_time_change = Mock(return_value=Mock())
    dt = types.ModuleType("homeassistant.util.dt")
    dt.now = datetime.now
    dt.utcnow = lambda: datetime.now(timezone.utc)
    util = types.ModuleType("homeassistant.util")
    util.dt = dt
    package = types.ModuleType("evohome_plus_pump_test")
    package.__path__ = [str(INTEGRATION)]
    spec = importlib.util.spec_from_file_location("evohome_plus_pump_test.pump", INTEGRATION / "pump.py")
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {
        "homeassistant": types.ModuleType("homeassistant"),
        "homeassistant.core": core,
        "homeassistant.const": const,
        "homeassistant.exceptions": exceptions,
        "homeassistant.helpers": types.ModuleType("homeassistant.helpers"),
        "homeassistant.helpers.event": event,
        "homeassistant.util": util,
        "homeassistant.util.dt": dt,
        "evohome_plus_pump_test": package,
    }):
        spec.loader.exec_module(module)
    module.test_error = exceptions.HomeAssistantError
    return module


class CirculationPumpTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.module = load_pump()
        self.config = {
            "name": "Home", "water_heater": "water_heater.home", "controller": "climate.home",
            "relay": "switch.pump", "run_minutes": 5, "interval_minutes": 60, "enabled": True,
        }
        self.states = {
            "water_heater.home": types.SimpleNamespace(state="auto", attributes={
                "status": {"state_status": {"state": "On", "mode": "FollowSchedule"}}}),
            "climate.home": types.SimpleNamespace(state="heat", attributes={
                "status": {"system_mode_status": {"mode": "Auto"}}}),
            "switch.pump": types.SimpleNamespace(state="off", attributes={}),
        }
        async def service(domain, action, data, blocking):
            self.states[data["entity_id"]].state = "on" if action == "turn_on" else "off"
        self.service = AsyncMock(side_effect=service)
        self.hass = types.SimpleNamespace(
            states=types.SimpleNamespace(get=self.states.get),
            services=types.SimpleNamespace(async_call=self.service),
            async_create_task=asyncio.create_task,
        )

    async def test_cycles_and_stops_for_off_away_and_unknown(self):
        pump = self.module.CirculationPump(self.hass, self.config)
        await pump.async_start()
        self.assertEqual(pump.status, "running")
        self.assertEqual(self.service.call_args.args[:2], ("switch", "turn_on"))
        self.assertAlmostEqual(self.module.async_call_later.call_args.args[1], 300, delta=1)
        pump._end = 0
        pump._next_start -= 300
        await pump._reconcile()
        self.assertEqual(self.service.call_args.args[:2], ("switch", "turn_off"))
        self.assertEqual(pump.status, "waiting")
        self.assertAlmostEqual(self.module.async_call_later.call_args.args[1], 3300, delta=1)
        pump._next_start = 0
        await pump._reconcile()
        self.assertEqual(self.service.call_args.args[:2], ("switch", "turn_on"))
        self.states["water_heater.home"].attributes["status"]["state_status"]["state"] = "Off"
        await pump._reconcile()
        self.assertEqual(pump.status, "hot_water_off")
        self.assertEqual(self.service.call_args.args[:2], ("switch", "turn_off"))
        self.states["water_heater.home"].attributes["status"]["state_status"]["state"] = "On"
        self.states["climate.home"].attributes["status"]["system_mode_status"]["mode"] = "Away"
        count = self.service.call_count
        await pump._reconcile()
        self.assertEqual(self.service.call_count, count)
        self.assertEqual(pump.status, "away")
        self.states["climate.home"].attributes["status"]["system_mode_status"]["mode"] = "Auto"
        await pump._reconcile()
        self.assertEqual(self.service.call_args.args[:2], ("switch", "turn_on"))
        self.states["water_heater.home"].state = "unavailable"
        await pump._reconcile()
        self.assertEqual(pump.status, "source_unavailable")
        self.assertEqual(self.service.call_args.args[:2], ("switch", "turn_off"))
        await pump.async_stop()

    async def test_manual_switch_changes_are_respected_until_next_cycle(self):
        pump = self.module.CirculationPump(self.hass, self.config)
        await pump.async_start()
        self.states["switch.pump"].state = "off"
        count = self.service.call_count
        await pump._reconcile()
        self.assertEqual(self.service.call_count, count)
        self.assertEqual(self.states["switch.pump"].state, "off")

        pump._end = 0
        await pump._reconcile()
        self.states["switch.pump"].state = "on"
        count = self.service.call_count
        await pump._reconcile()
        self.assertEqual(self.service.call_count, count)
        self.assertEqual(self.states["switch.pump"].state, "on")

        pump._next_start = 0
        await pump._reconcile()
        self.assertEqual(self.service.call_args.args[:2], ("switch", "turn_on"))
        pump._end = 0
        await pump._reconcile()
        self.assertEqual(self.states["switch.pump"].state, "off")
        await pump.async_stop()

    async def test_manual_on_is_not_forced_off_when_idle_or_disabled(self):
        self.config["enabled"] = False
        pump = self.module.CirculationPump(self.hass, self.config)
        self.states["switch.pump"].state = "on"
        await pump.async_start()
        self.service.assert_not_called()
        self.assertEqual(self.states["switch.pump"].state, "on")
        await pump.async_stop()
        self.service.assert_not_called()

        self.config["enabled"] = True
        self.states["water_heater.home"].attributes["status"]["state_status"]["state"] = "Off"
        pump = self.module.CirculationPump(self.hass, self.config)
        await pump.async_start()
        self.service.assert_not_called()
        self.assertEqual(self.states["switch.pump"].state, "on")
        await pump.async_stop()
        self.service.assert_not_called()

    async def test_disabling_stops_automatic_run_but_allows_manual_on(self):
        pump = self.module.CirculationPump(self.hass, self.config)
        await pump.async_start()
        self.config["enabled"] = False
        await pump._reconcile()
        self.assertEqual(self.states["switch.pump"].state, "off")
        self.states["switch.pump"].state = "on"
        count = self.service.call_count
        await pump._reconcile()
        self.assertEqual(self.service.call_count, count)
        await pump.async_stop()
        self.assertEqual(self.states["switch.pump"].state, "on")

    async def test_custom_window_boundaries_override_and_away(self):
        self.config.update(schedule_mode="custom", window_start="06:00:00", window_end="22:00:00")
        current = [datetime(2026, 12, 6, 5, 59)]
        self.module.dt_util.now = lambda: current[0]
        pump = self.module.CirculationPump(self.hass, self.config)
        await pump.async_start()
        self.assertEqual(pump.status, "outside_schedule")
        self.service.assert_not_called()
        self.module.async_track_time_change.assert_called_once()
        current[0] = datetime(2026, 12, 6, 6, 0)
        self.module.async_track_time_change.call_args.args[1](current[0])
        await asyncio.sleep(0)
        self.assertEqual(pump.status, "running")
        current[0] = datetime(2026, 12, 6, 22, 0)
        await pump._reconcile()
        self.assertEqual(pump.status, "outside_schedule")
        self.assertEqual(self.states["switch.pump"].state, "off")
        self.states["water_heater.home"].attributes["status"]["state_status"]["mode"] = "TemporaryOverride"
        await pump._reconcile()
        self.assertEqual(pump.status, "running")
        self.states["climate.home"].attributes["status"]["system_mode_status"]["mode"] = "Away"
        await pump._reconcile()
        self.assertEqual(pump.status, "away")
        self.assertEqual(self.states["switch.pump"].state, "off")
        await pump.async_stop()
        self.module.async_track_time_change.return_value.assert_called_once()

    async def test_overnight_and_unknown_override(self):
        self.config.update(schedule_mode="custom", window_start="22:00", window_end="06:00")
        water = self.states["water_heater.home"]
        for hour, expected in ((21, False), (22, True), (0, True), (5, True), (6, False)):
            self.assertEqual(self.module.within_window(
                self.config, water, datetime(2026, 12, 6, hour)), expected)
        water.attributes["status"]["state_status"]["mode"] = "unexpected"
        self.assertFalse(self.module.within_window(self.config, water, datetime(2026, 12, 6, 12)))
        water.attributes["status"]["state_status"]["mode"] = "PermanentOverride"
        self.assertTrue(self.module.within_window(self.config, water, datetime(2026, 12, 6, 12)))
        water.attributes["status"]["state_status"]["state"] = "Off"
        self.assertFalse(self.module.pump_eligible(water, self.states["climate.home"]))
        self.assertFalse(self.module.within_window(
            {**self.config, "schedule_mode": "invalid"}, water, datetime(2026, 12, 6, 12)))

    async def test_unavailable_relay_stops_and_retries_failed_off(self):
        pump = self.module.CirculationPump(self.hass, self.config)
        await pump.async_start()
        self.states["switch.pump"].state = "unavailable"
        self.service.side_effect = self.module.test_error("offline")
        with self.assertLogs(self.module._LOGGER, level="ERROR"):
            await pump._reconcile()
        self.assertEqual(self.service.call_args.args[:2], ("switch", "turn_off"))
        self.assertEqual(pump.status, "switch_error")
        self.assertEqual(self.module.async_call_later.call_args.args[1], 30)
        self.service.side_effect = None
        await pump._reconcile()
        self.assertFalse(pump._running)
        await pump.async_stop()

    async def test_source_change_during_switch_on_turns_pump_back_off(self):
        pump = self.module.CirculationPump(self.hass, self.config)
        started = asyncio.Event()
        release = asyncio.Event()

        async def service(domain, action, data, blocking):
            if action == "turn_on":
                started.set()
                await release.wait()
            self.states[data["entity_id"]].state = "on" if action == "turn_on" else "off"

        self.service.side_effect = service
        start = asyncio.create_task(pump.async_start())
        await started.wait()
        self.states["water_heater.home"].attributes["status"]["state_status"]["state"] = "Off"
        pump._changed(None)
        release.set()
        await start
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        self.assertEqual(self.states["switch.pump"].state, "off")
        self.assertEqual(pump.status, "hot_water_off")
        await pump.async_stop()

    async def test_two_pumps_and_manual_override(self):
        other = {**self.config, "name": "Other", "water_heater": "water_heater.other",
                 "controller": "climate.other", "relay": "switch.other"}
        self.states.update({
            "water_heater.other": types.SimpleNamespace(state="on", attributes={
                "status": {"state_status": {"state": "On", "mode": "TemporaryOverride"}}}),
            "climate.other": types.SimpleNamespace(state="heat", attributes={
                "status": {"system_mode_status": {"mode": "AutoWithEco"}}}),
            "switch.other": types.SimpleNamespace(state="off", attributes={}),
        })
        first = self.module.CirculationPump(self.hass, self.config)
        second = self.module.CirculationPump(self.hass, other)
        await first.async_start()
        await second.async_start()
        self.states["water_heater.home"].attributes["status"]["state_status"]["state"] = "Off"
        await first._reconcile()
        self.assertEqual(self.states["switch.pump"].state, "off")
        self.assertEqual(self.states["switch.other"].state, "on")
        await first.async_stop()
        await second.async_stop()
        self.assertEqual(self.states["switch.other"].state, "off")

    async def test_unknown_status_and_switch_failures_are_safe(self):
        pump = self.module.CirculationPump(self.hass, self.config)
        self.states["water_heater.home"].attributes["status"] = {}
        await pump.async_start()
        self.service.assert_not_called()
        self.states["water_heater.home"].attributes["status"] = {"state_status": {"state": "On"}}
        self.service.side_effect = self.module.test_error("offline")
        with self.assertLogs(self.module._LOGGER, level="ERROR"):
            await pump._reconcile()
        self.assertTrue(pump._running)
        self.assertEqual(self.service.call_args.args[:2], ("switch", "turn_off"))
        self.assertEqual(self.module.async_call_later.call_args.args[1], 30)
        self.service.side_effect = None
        await pump.async_stop()

    async def test_on_failure_is_reported_after_successful_cleanup(self):
        pump = self.module.CirculationPump(self.hass, self.config)
        async def service(domain, action, data, blocking):
            if action == "turn_on":
                raise self.module.test_error("relay rejected on")
        self.service.side_effect = service
        with self.assertLogs(self.module._LOGGER, level="ERROR") as logs:
            await pump.async_start()
        self.assertEqual(pump.status, "switch_error")
        self.assertIn("relay rejected on", logs.output[0])
        self.assertEqual(self.service.call_args.args[:2], ("switch", "turn_off"))
        self.assertEqual(self.module.async_call_later.call_args.args[1], 30)
        await pump.async_stop()


def load_sensors(platform="sensor"):
    class SensorEntity:
        async def async_added_to_hass(self):
            pass

        def async_on_remove(self, remove):
            self.remove = remove

        def async_write_ha_state(self):
            self.writes += 1

    sensor = types.ModuleType("homeassistant.components.sensor")
    sensor.SensorEntity = SensorEntity
    sensor.SensorDeviceClass = types.SimpleNamespace(TEMPERATURE="temperature")
    sensor.SensorStateClass = types.SimpleNamespace(MEASUREMENT="measurement")
    binary_sensor = types.ModuleType("homeassistant.components.binary_sensor")
    binary_sensor.BinarySensorEntity = SensorEntity
    binary_sensor.BinarySensorDeviceClass = types.SimpleNamespace(HEAT="heat", BATTERY="battery")
    const = types.ModuleType("homeassistant.const")
    const.UnitOfTemperature = types.SimpleNamespace(CELSIUS="°C")
    const.STATE_UNAVAILABLE = "unavailable"
    const.STATE_UNKNOWN = "unknown"
    core = types.ModuleType("homeassistant.core")
    core.callback = lambda func: func
    event = types.ModuleType("homeassistant.helpers.event")
    event.TrackStates = lambda **kwargs: types.SimpleNamespace(**kwargs)
    event.async_track_state_change_filtered = Mock()

    class FakeRegistry:
        def __init__(self):
            self.sources = {}
            self.entities = {}

        def async_get(self, entity_id):
            source_id = self.sources.get(entity_id)
            return types.SimpleNamespace(id=source_id) if source_id else None

        def async_get_entity_id(self, domain, platform, unique_id):
            return self.entities.get((domain, platform, unique_id))

        def async_update_entity(self, entity_id, *, new_unique_id):
            old_key = next(key for key, value in self.entities.items() if value == entity_id)
            del self.entities[old_key]
            self.entities[(old_key[0], old_key[1], new_unique_id)] = entity_id

    registry = FakeRegistry()
    entity_registry = types.ModuleType("homeassistant.helpers.entity_registry")
    entity_registry.async_get = lambda hass: registry
    package = types.ModuleType("evohome_plus_sensor_test")
    package.__path__ = [str(INTEGRATION)]
    spec = importlib.util.spec_from_file_location(
        f"evohome_plus_sensor_test.{platform}", INTEGRATION / f"{platform}.py"
    )
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {
        "homeassistant": types.ModuleType("homeassistant"),
        "homeassistant.components": types.ModuleType("homeassistant.components"),
        "homeassistant.components.sensor": sensor,
        "homeassistant.components.binary_sensor": binary_sensor,
        "homeassistant.const": const,
        "homeassistant.core": core,
        "homeassistant.helpers": types.ModuleType("homeassistant.helpers"),
        "homeassistant.helpers.event": event,
        "homeassistant.helpers.entity_registry": entity_registry,
        "evohome_plus_sensor_test": package,
    }):
        spec.loader.exec_module(module)
    module.test_registry = registry
    return module


class OffTemperatureTests(unittest.IsolatedAsyncioTestCase):
    async def test_sensor_reflects_options_and_notifies_on_update(self):
        module = load_sensors()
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

    async def test_pump_status_sensor_updates_and_identifies_sources(self):
        module = load_sensors()
        pump = types.SimpleNamespace(
            config={"name": "Home", "relay": "switch.pump", "water_heater": "water_heater.home",
                    "controller": "climate.home"},
            status="waiting", update_status=None,
        )
        sensor = module.CirculationPumpStatusSensor("pump1", pump)
        sensor.writes = 0
        await sensor.async_added_to_hass()
        self.assertEqual(sensor.native_value, "waiting")
        self.assertEqual(sensor.extra_state_attributes, {
            "pump_relay": "switch.pump",
            "water_heater": "water_heater.home",
            "controller": "climate.home",
        })
        pump.status = "running"
        pump.update_status()
        self.assertEqual(sensor.native_value, "running")
        self.assertEqual(sensor.writes, 1)


class ZoneTemperatureTests(unittest.IsolatedAsyncioTestCase):
    async def test_discovery_updates_rename_and_unavailability(self):
        module = load_sensors()
        def state(entity_id, status, temp, value="heat", unit=None):
            return types.SimpleNamespace(entity_id=entity_id, state=value, attributes={
                "status": status, "current_temperature": temp, "friendly_name": "Living",
                **({"temperature_unit": unit} if unit else {}),
            })

        zone = state("climate.living", {"zone_id": "123"}, 19.5)
        controller = state("climate.controller", {"system_id": "100"}, 20)
        states = {zone.entity_id: zone, controller.entity_id: controller}
        hass = types.SimpleNamespace(
            data={},
            states=types.SimpleNamespace(get=states.get, async_all=lambda domain: list(states.values())),
            config=types.SimpleNamespace(units=types.SimpleNamespace(temperature_unit="°C")),
        )
        entry = types.SimpleNamespace(entry_id="entry", options={}, async_on_unload=Mock())
        added = []
        await module.async_setup_entry(hass, entry, lambda entities: added.extend(entities))
        self.assertEqual(len(added), 2)
        sensor = added[1]
        self.assertEqual(sensor._attr_unique_id, "zone_123_temperature")
        self.assertEqual(sensor._attr_device_class, "temperature")
        self.assertEqual(sensor._attr_state_class, "measurement")
        self.assertEqual(sensor.native_unit_of_measurement, "°C")
        self.assertEqual(sensor.native_value, 19.5)
        self.assertEqual(sensor.name, "Living temperature")
        self.assertTrue(sensor.available)
        sensor.writes = 0
        await sensor.async_added_to_hass()
        changed = module.zone_helpers.async_track_state_change_filtered.call_args.args[2]
        zone.attributes["current_temperature"] = 20
        changed(types.SimpleNamespace(data={"entity_id": zone.entity_id, "new_state": zone}))
        self.assertEqual(sensor.native_value, 20)
        self.assertEqual(sensor.writes, 1)
        zone.state = "unavailable"
        changed(types.SimpleNamespace(data={"entity_id": zone.entity_id, "new_state": zone}))
        self.assertFalse(sensor.available)
        self.assertIsNone(sensor.native_value)
        del states[zone.entity_id]
        renamed = state("climate.renamed", {"zone_id": "123"}, 68, unit="°F")
        states[renamed.entity_id] = renamed
        changed(types.SimpleNamespace(data={"entity_id": renamed.entity_id, "new_state": renamed}))
        self.assertEqual(len(added), 2)
        self.assertEqual(sensor.source_entity_id, "climate.renamed")
        self.assertEqual(sensor.native_value, 68)
        self.assertEqual(sensor.native_unit_of_measurement, "°F")
        self.assertEqual(sensor._attr_unique_id, "zone_123_temperature")
        new_zone = state("climate.kitchen", {"zone_id": "456"}, 18)
        new_zone.state = "unavailable"
        new_zone.attributes["status"] = {}
        states[new_zone.entity_id] = new_zone
        changed(types.SimpleNamespace(data={"entity_id": new_zone.entity_id, "new_state": new_zone}))
        self.assertEqual(len(added), 2)
        new_zone.state = "heat"
        new_zone.attributes["status"] = {"zone_id": "456"}
        changed(types.SimpleNamespace(data={"entity_id": new_zone.entity_id, "new_state": new_zone}))
        self.assertEqual(len(added), 3)
        self.assertEqual(added[2]._attr_unique_id, "zone_456_temperature")
        del states[renamed.entity_id]
        changed(types.SimpleNamespace(data={"entity_id": renamed.entity_id, "new_state": None}))
        self.assertFalse(sensor.available)
        self.assertIsNone(sensor.native_value)
        entry.async_on_unload.assert_called_once_with(
            module.zone_helpers.async_track_state_change_filtered.return_value.async_remove
        )

    async def test_missing_and_invalid_values_do_not_create_false_measurements(self):
        module = load_sensors()
        zone = types.SimpleNamespace(state="heat", attributes={"current_temperature": None})
        hass = types.SimpleNamespace(
            states=types.SimpleNamespace(get=lambda entity_id: zone),
            config=types.SimpleNamespace(units=types.SimpleNamespace(temperature_unit="°F")),
        )
        sensor = module.ZoneTemperatureSensor(hass, "climate.living", "123")
        self.assertIsNone(sensor.native_value)
        self.assertEqual(sensor.native_unit_of_measurement, "°F")
        for value in ("invalid", float("nan"), float("inf")):
            zone.attributes["current_temperature"] = value
            with self.assertLogs(module.zone_helpers._LOGGER, level="WARNING"):
                self.assertIsNone(sensor.native_value)


class ZoneHeatCallTests(unittest.IsolatedAsyncioTestCase):
    async def test_discovery_updates_and_source_lifecycle(self):
        module = load_sensors("binary_sensor")

        def state(entity_id, zone_id, current, target):
            return types.SimpleNamespace(
                entity_id=entity_id, state="heat",
                attributes={"status": {"zone_id": zone_id}, "friendly_name": "Office",
                            "current_temperature": current, "temperature": target},
            )

        zone = state("climate.office", "123", 19, 20)
        controller = state("climate.controller", None, 18, 20)
        module.test_registry.sources["climate.office"] = "source1"
        states = {zone.entity_id: zone, controller.entity_id: controller}
        hass = types.SimpleNamespace(
            states=types.SimpleNamespace(get=states.get, async_all=lambda domain: list(states.values())),
        )
        entry = types.SimpleNamespace(async_on_unload=Mock())
        added = []
        await module.async_setup_entry(hass, entry, lambda entities: added.extend(
            entity for entity in entities if entity._attr_device_class == "heat"
        ))
        self.assertEqual(len(added), 1)
        sensor = added[0]
        self.assertEqual(sensor._attr_unique_id, "zone_registry_source1_heat_call")
        self.assertEqual(sensor._attr_device_class, "heat")
        self.assertEqual(sensor.name, "Office call for heat (climate.office)")
        self.assertEqual(sensor.extra_state_attributes["source_entity_id"], "climate.office")
        self.assertTrue(sensor.is_on)
        sensor.writes = 0
        await sensor.async_added_to_hass()
        changed = module.zone_helpers.async_track_state_change_filtered.call_args_list[0].args[2]
        zone.attributes["current_temperature"] = 20
        changed(types.SimpleNamespace(data={"entity_id": zone.entity_id, "new_state": zone}))
        self.assertFalse(sensor.is_on)
        self.assertEqual(sensor.writes, 1)
        zone.attributes["temperature"] = 18
        self.assertFalse(sensor.is_on)
        zone.state = "unavailable"
        changed(types.SimpleNamespace(data={"entity_id": zone.entity_id, "new_state": zone}))
        self.assertFalse(sensor.available)
        self.assertIsNone(sensor.is_on)
        del states[zone.entity_id]
        del module.test_registry.sources[zone.entity_id]
        renamed = state("climate.renamed", "123", "19", "20")
        module.test_registry.sources[renamed.entity_id] = "source1"
        states[renamed.entity_id] = renamed
        changed(types.SimpleNamespace(data={"entity_id": renamed.entity_id, "new_state": renamed}))
        self.assertEqual(len(added), 1)
        self.assertEqual(sensor.source_entity_id, renamed.entity_id)
        self.assertTrue(sensor.is_on)
        new_zone = state("climate.kitchen", "456", 21, 20)
        module.test_registry.sources[new_zone.entity_id] = "source2"
        states[new_zone.entity_id] = new_zone
        changed(types.SimpleNamespace(data={"entity_id": new_zone.entity_id, "new_state": new_zone}))
        self.assertEqual(len(added), 2)
        self.assertEqual(added[1]._attr_unique_id, "zone_registry_source2_heat_call")
        self.assertFalse(added[1].is_on)
        del states[renamed.entity_id]
        changed(types.SimpleNamespace(data={"entity_id": renamed.entity_id, "new_state": None}))
        self.assertFalse(sensor.available)
        self.assertIsNone(sensor.is_on)
        self.assertEqual(entry.async_on_unload.call_count, 2)

    async def test_missing_and_invalid_temperatures_are_unknown(self):
        module = load_sensors("binary_sensor")
        zone = types.SimpleNamespace(state="heat", attributes={
            "current_temperature": 19, "temperature": 20,
        })
        hass = types.SimpleNamespace(states=types.SimpleNamespace(get=lambda entity_id: zone))
        sensor = module.ZoneHeatCallSensor(hass, "climate.office", "test")
        for attribute in ("current_temperature", "temperature"):
            for value in (None, "invalid", float("nan"), float("inf")):
                zone.attributes[attribute] = value
                if value is None:
                    self.assertIsNone(sensor.is_on)
                else:
                    with self.assertLogs(module.zone_helpers._LOGGER, level="WARNING"):
                        self.assertIsNone(sensor.is_on)
            zone.attributes[attribute] = 19 if attribute == "current_temperature" else 20
        zone.state = "unknown"
        self.assertFalse(sensor.available)
        self.assertIsNone(sensor.is_on)

    async def test_copied_zone_sources_and_legacy_migration(self):
        module = load_sensors("binary_sensor")
        registry = module.test_registry
        registry.sources = {"climate.office": "first", "climate.office_2": "second"}
        legacy_key = ("binary_sensor", "evohome_plus", "zone_123_heat_call")
        registry.entities[legacy_key] = "binary_sensor.office_call_for_heat"

        def state(entity_id, current):
            return types.SimpleNamespace(
                entity_id=entity_id, state="heat",
                attributes={"status": {"zone_id": "123"}, "friendly_name": "Office",
                            "current_temperature": current, "temperature": 20},
            )

        first = state("climate.office", 19)
        second = state("climate.office_2", 21)
        states = {first.entity_id: first, second.entity_id: second}
        hass = types.SimpleNamespace(
            states=types.SimpleNamespace(get=states.get, async_all=lambda domain: list(states.values())),
        )
        entry = types.SimpleNamespace(async_on_unload=Mock())
        added = []
        await module.async_setup_entry(hass, entry, lambda entities: added.extend(
            entity for entity in entities if entity._attr_device_class == "heat"
        ))
        self.assertEqual(len(added), 2)
        self.assertEqual(added[0]._attr_unique_id, "zone_registry_first_heat_call")
        self.assertEqual(added[1]._attr_unique_id, "zone_registry_second_heat_call")
        self.assertEqual(added[0].name, "Office call for heat (climate.office)")
        self.assertEqual(added[1].name, "Office call for heat (climate.office_2)")
        self.assertTrue(added[0].is_on)
        self.assertFalse(added[1].is_on)
        self.assertEqual(
            registry.entities[("binary_sensor", "evohome_plus", added[0]._attr_unique_id)],
            "binary_sensor.office_call_for_heat",
        )
        self.assertNotIn(legacy_key, registry.entities)

        for sensor in added:
            sensor.writes = 0
            await sensor.async_added_to_hass()
        changed = module.zone_helpers.async_track_state_change_filtered.call_args_list[0].args[2]
        second.attributes["current_temperature"] = 18
        changed(types.SimpleNamespace(data={"entity_id": second.entity_id, "new_state": second}))
        self.assertTrue(added[1].is_on)
        self.assertEqual((added[0].writes, added[1].writes), (0, 1))

        registry.entities[("binary_sensor", "evohome_plus", added[1]._attr_unique_id)] = (
            "binary_sensor.office_2_call_for_heat"
        )
        states = {second.entity_id: second, first.entity_id: first}
        reloaded = []
        await module.async_setup_entry(hass, entry, lambda entities: reloaded.extend(
            entity for entity in entities if entity._attr_device_class == "heat"
        ))
        self.assertEqual(
            {sensor.source_entity_id: sensor._attr_unique_id for sensor in reloaded},
            {"climate.office": "zone_registry_first_heat_call",
             "climate.office_2": "zone_registry_second_heat_call"},
        )

    async def test_source_registration_after_discovery(self):
        module = load_sensors("binary_sensor")
        zone = types.SimpleNamespace(
            entity_id="climate.office", state="heat",
            attributes={"status": {"zone_id": "123"}, "current_temperature": 19, "temperature": 20},
        )
        states = {zone.entity_id: zone}
        hass = types.SimpleNamespace(
            states=types.SimpleNamespace(get=states.get, async_all=lambda domain: list(states.values())),
        )
        entry = types.SimpleNamespace(async_on_unload=Mock())
        added = []
        with self.assertLogs(module._LOGGER, level="WARNING"):
            await module.async_setup_entry(hass, entry, lambda entities: added.extend(
                entity for entity in entities if entity._attr_device_class == "heat"
            ))
        self.assertEqual(added, [])
        module.test_registry.sources[zone.entity_id] = "source1"
        changed = module.zone_helpers.async_track_state_change_filtered.call_args_list[0].args[2]
        changed(types.SimpleNamespace(data={"entity_id": zone.entity_id, "new_state": zone}))
        self.assertEqual(len(added), 1)
        self.assertTrue(added[0].is_on)


if __name__ == "__main__":
    unittest.main()
