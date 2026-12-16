"""Tests for zone battery sensors and notification delivery."""

import asyncio
import copy
import importlib.util
import sys
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch

from test_setup import INTEGRATION, load_sensors


def load_battery():
    sensors = load_sensors("binary_sensor")
    core = types.ModuleType("homeassistant.core")
    core.callback = lambda func: func
    exceptions = types.ModuleType("homeassistant.exceptions")
    exceptions.HomeAssistantError = type("HomeAssistantError", (Exception,), {})
    registry = types.ModuleType("homeassistant.helpers.entity_registry")
    registry.async_get = lambda hass: hass.registry
    event = types.ModuleType("homeassistant.helpers.event")
    event.TrackStates = lambda **kwargs: kwargs
    event.async_call_later = Mock(return_value=Mock())
    event.async_track_state_change_filtered = Mock(
        return_value=types.SimpleNamespace(async_remove=Mock())
    )
    storage = types.ModuleType("homeassistant.helpers.storage")

    class Store:
        def __init__(self, hass, version, key):
            self.hass = hass

        async def async_load(self):
            return copy.deepcopy(self.hass.saved)

        async def async_save(self, data):
            self.hass.saved = copy.deepcopy(data)

    storage.Store = Store
    package = types.ModuleType("evohome_plus_battery_test")
    package.__path__ = [str(INTEGRATION)]

    def find_evo_entity(hass, entity_id):
        entity = hass.evo_entities.get(entity_id)
        if entity is None:
            raise exceptions.HomeAssistantError(f"{entity_id} not found")
        return entity, entity._evo_device

    package._find_evo_entity = find_evo_entity
    spec = importlib.util.spec_from_file_location(
        "evohome_plus_battery_test.battery", INTEGRATION / "battery.py"
    )
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {
        "homeassistant": types.ModuleType("homeassistant"),
        "homeassistant.core": core,
        "homeassistant.exceptions": exceptions,
        "homeassistant.helpers": types.ModuleType("homeassistant.helpers"),
        "homeassistant.helpers.entity_registry": registry,
        "homeassistant.helpers.event": event,
        "homeassistant.helpers.storage": storage,
        "evohome_plus_battery_test": package,
        "evohome_plus_battery_test.zone": sensors.zone_helpers,
    }):
        spec.loader.exec_module(module)
    module.test_error = exceptions.HomeAssistantError
    return module


class BatterySensorTests(unittest.IsolatedAsyncioTestCase):
    async def test_zone_discovery_fault_formats_and_unavailable(self):
        module = load_sensors("binary_sensor")
        zone = types.SimpleNamespace(
            entity_id="climate.office", state="heat",
            attributes={"friendly_name": "Office", "status": {
                "zone_id": "123", "active_faults": [],
            }},
        )
        states = {zone.entity_id: zone}
        hass = types.SimpleNamespace(states=types.SimpleNamespace(
            get=states.get, async_all=lambda domain: list(states.values())
        ))
        module.test_registry.sources[zone.entity_id] = "source1"
        added = []
        entry = types.SimpleNamespace(async_on_unload=Mock())
        await module.async_setup_entry(hass, entry, added.extend)
        battery = next(entity for entity in added if entity._attr_device_class == "battery")
        self.assertFalse(battery.is_on)
        self.assertEqual(battery.extra_state_attributes["source_entity_id"], zone.entity_id)
        battery.writes = 0
        await battery.async_added_to_hass()
        changed = module.zone_helpers.async_track_state_change_filtered.call_args_list[1].args[2]
        for key, fault_key, value in (
            ("active_faults", "faultType", "TempZoneActuatorLowBattery"),
            ("activeFaults", "fault_type", "temp_zone_sensor_low_battery"),
        ):
            zone.attributes["status"] = {
                "zone_id": "123", key: [{"faultType": "SensorFault"}, {fault_key: value}]
            }
            changed(types.SimpleNamespace(data={"entity_id": zone.entity_id, "new_state": zone}))
            self.assertTrue(battery.is_on)
            self.assertEqual(battery.extra_state_attributes["fault_types"], [value])
        self.assertEqual(battery.writes, 2)
        zone.attributes["status"]["activeFaults"] = [{"faultType": "SensorFault"}]
        self.assertFalse(battery.is_on)
        zone.attributes["status"]["activeFaults"] = [{"unknown": "invalid"}]
        self.assertIsNone(battery.is_on)
        zone.state = "unavailable"
        self.assertFalse(battery.available)
        self.assertIsNone(battery.is_on)


class BatteryNotificationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.module = load_battery()
        self.zone = types.SimpleNamespace(
            entity_id="climate.office", state="heat",
            attributes={"friendly_name": "Office", "status": {
                "zone_id": "123",
                "active_faults": [{"faultType": "TempZoneActuatorLowBattery"}],
            }},
        )
        self.controller = types.SimpleNamespace(
            entity_id="climate.barn", state="heat",
            attributes={"friendly_name": "Bank Farm Barn", "status": {"system_id": "42"}},
        )
        self.other_controller = types.SimpleNamespace(
            entity_id="climate.house", state="heat",
            attributes={"friendly_name": "Bank Farm", "status": {"system_id": "43"}},
        )
        controller_device = object()
        self.hass = types.SimpleNamespace(
            saved=None,
            registry=types.SimpleNamespace(async_get=lambda entity_id: types.SimpleNamespace(
                id="source1", platform="evohome", config_entry_id="entry",
            )),
            states=types.SimpleNamespace(
                async_all=lambda domain: (
                    [self.zone, self.other_controller, self.controller] if domain == "climate" else []
                ),
                get=lambda entity_id: types.SimpleNamespace(state="unknown"),
            ),
            services=types.SimpleNamespace(async_call=AsyncMock(), has_service=lambda domain, service: True),
            async_create_task=asyncio.create_task,
            evo_entities={
                self.zone.entity_id: types.SimpleNamespace(_evo_tcs=controller_device, _evo_device=object()),
                self.controller.entity_id: types.SimpleNamespace(_evo_device=controller_device),
                self.other_controller.entity_id: types.SimpleNamespace(_evo_device=object()),
            },
        )
        self.entry = types.SimpleNamespace(options={
            "battery_notify_targets": ["service:mobile_app_phone", "entity:notify.tablet"],
            "battery_persistent_notification": True,
        })

    async def test_episode_persists_across_restart_and_resets_only_on_clear(self):
        notifier = self.module.BatteryNotifications(self.hass, self.entry)
        await notifier.async_start()
        calls = self.hass.services.async_call
        self.assertEqual(calls.await_count, 3)
        self.assertEqual(calls.await_args_list[0].args[:2], ("notify", "mobile_app_phone"))
        self.assertEqual(calls.await_args_list[1].args[:2], ("notify", "send_message"))
        self.assertEqual(calls.await_args_list[2].args[:2], ("persistent_notification", "create"))
        for call in calls.await_args_list:
            self.assertEqual(call.args[2]["title"], "🪫 Low Battery: Bank Farm Barn — Office")
            self.assertEqual(
                call.args[2]["message"],
                "Low battery detected: Bank Farm Barn — Office Radiator Valve (TRV).",
            )
        await notifier.async_stop()
        notifier = self.module.BatteryNotifications(self.hass, self.entry)
        await notifier.async_start()
        self.assertEqual(calls.await_count, 3)
        self.zone.state = "unavailable"
        await notifier._process(self.zone)
        self.zone.state = "heat"
        self.zone.attributes["status"]["active_faults"] = None
        await notifier._process(self.zone)
        self.assertEqual(calls.await_count, 3)
        self.zone.attributes["status"]["active_faults"] = []
        await notifier._process(self.zone)
        self.assertEqual(calls.await_args.args[:2], ("persistent_notification", "dismiss"))
        self.zone.attributes["status"]["active_faults"] = [{"faultType": "TempZoneActuatorLowBattery"}]
        await notifier._process(self.zone)
        self.assertEqual(calls.await_count, 10)
        await notifier.async_stop()

    async def test_failed_destination_retries_without_repeating_successes(self):
        async def send(domain, service, data, blocking):
            if service == "mobile_app_phone" and not self.succeed:
                raise self.module.test_error("offline")

        self.succeed = False
        self.hass.services.async_call.side_effect = send
        notifier = self.module.BatteryNotifications(self.hass, self.entry)
        with self.assertLogs(self.module._LOGGER, level="ERROR"):
            await notifier.async_start()
        self.assertEqual(self.hass.saved["source1"]["tempzoneactuatorlowbattery"]["sent"],
                         ["entity:notify.tablet", "persistent"])
        self.module.async_call_later.assert_called_once()
        self.succeed = True
        await notifier._check_all()
        self.assertEqual(self.hass.services.async_call.await_count, 4)
        self.assertIn("service:mobile_app_phone", self.hass.saved["source1"]["tempzoneactuatorlowbattery"]["sent"])
        await notifier.async_stop()

    async def test_unavailable_target_is_not_recorded_as_delivered(self):
        self.hass.states.get = lambda entity_id: None
        notifier = self.module.BatteryNotifications(self.hass, self.entry)
        with self.assertLogs(self.module._LOGGER, level="ERROR"):
            await notifier.async_start()
        self.assertNotIn("entity:notify.tablet", self.hass.saved["source1"]["tempzoneactuatorlowbattery"]["sent"])
        self.assertEqual(self.hass.services.async_call.await_count, 2)
        self.hass.states.get = lambda entity_id: types.SimpleNamespace(state="unknown")
        await notifier._check_all()
        self.assertIn("entity:notify.tablet", self.hass.saved["source1"]["tempzoneactuatorlowbattery"]["sent"])
        await notifier.async_stop()

    async def test_independent_faults_clear_and_recur(self):
        self.entry.options = {"battery_notify_targets": ["service:mobile_app_phone"]}
        notifier = self.module.BatteryNotifications(self.hass, self.entry)
        await notifier.async_start()
        faults = self.zone.attributes["status"]["active_faults"]
        faults.append({"faultType": "TempZoneActuatorCommunicationLost"})
        await notifier._process(self.zone)
        calls = self.hass.services.async_call
        self.assertEqual(calls.await_count, 2)
        self.assertIn("Communication Lost", calls.await_args.args[2]["title"])
        faults.pop(0)
        await notifier._process(self.zone)
        self.assertEqual(calls.await_count, 3)
        self.assertIn("Low battery cleared", calls.await_args.args[2]["message"])
        self.assertIn("tempzoneactuatorcommunicationlost", self.hass.saved["source1"])
        faults.append({"faultType": "TempZoneActuatorLowBattery"})
        await notifier._process(self.zone)
        self.assertEqual(calls.await_count, 4)
        self.assertIn("Low Battery", calls.await_args.args[2]["title"])
        await notifier.async_stop()

    async def test_legacy_state_migrates_without_duplicate_and_dismisses(self):
        self.hass.saved = {"source1": ["service:mobile_app_phone", "persistent"]}
        self.entry.options = {
            "battery_notify_targets": ["service:mobile_app_phone"],
            "battery_persistent_notification": True,
        }
        notifier = self.module.BatteryNotifications(self.hass, self.entry)
        await notifier.async_start()
        self.assertEqual(self.hass.services.async_call.await_count, 0)
        self.zone.attributes["status"]["active_faults"] = []
        await notifier._process(self.zone)
        calls = self.hass.services.async_call.await_args_list
        self.assertEqual(len(calls), 3)
        self.assertIn("Low battery cleared", calls[0].args[2]["message"])
        self.assertEqual(calls[-1].args[2]["notification_id"], "evohome_plus_battery_source1")
        self.assertEqual(self.hass.saved, {})
        await notifier.async_stop()

    async def test_legacy_multiple_battery_faults_keep_shared_alert_until_last_clear(self):
        self.hass.saved = {"source1": ["persistent"]}
        self.entry.options = {"battery_persistent_notification": True}
        faults = self.zone.attributes["status"]["active_faults"]
        faults.append({"faultType": "TempZoneSensorLowBattery"})
        notifier = self.module.BatteryNotifications(self.hass, self.entry)
        await notifier.async_start()
        self.hass.services.async_call.assert_not_awaited()
        faults.pop(0)
        await notifier._process(self.zone)
        calls = self.hass.services.async_call.await_args_list
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].args[1], "create")
        faults.clear()
        await notifier._process(self.zone)
        calls = self.hass.services.async_call.await_args_list
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[-1].args[2]["notification_id"], "evohome_plus_battery_source1")
        await notifier.async_stop()

    async def test_recovery_retry_survives_restart_and_recurrence(self):
        self.entry.options = {"battery_notify_targets": ["service:mobile_app_phone", "entity:notify.tablet"]}
        self.fail_clear = True

        async def send(domain, service, data, blocking):
            if service == "mobile_app_phone" and "cleared" in data["message"] and self.fail_clear:
                raise self.module.test_error("offline")

        self.hass.services.async_call.side_effect = send
        notifier = self.module.BatteryNotifications(self.hass, self.entry)
        await notifier.async_start()
        self.zone.attributes["status"]["active_faults"] = []
        with self.assertLogs(self.module._LOGGER, level="ERROR"):
            await notifier._process(self.zone)
        await notifier.async_stop()
        self.zone.attributes["status"]["active_faults"] = [{"faultType": "TempZoneActuatorLowBattery"}]
        self.fail_clear = False
        notifier = self.module.BatteryNotifications(self.hass, self.entry)
        await notifier.async_start()
        calls = self.hass.services.async_call.await_args_list
        self.assertEqual(len(calls), 7)
        self.assertIn("cleared", calls[4].args[2]["message"])
        self.assertIn("detected", calls[5].args[2]["message"])
        self.assertIn("detected", calls[6].args[2]["message"])
        await notifier.async_stop()

    async def test_never_delivered_fault_has_no_clearance(self):
        self.entry.options = {"battery_notify_targets": ["service:mobile_app_phone"]}
        self.hass.services.async_call.side_effect = self.module.test_error("offline")
        notifier = self.module.BatteryNotifications(self.hass, self.entry)
        with self.assertLogs(self.module._LOGGER, level="ERROR"):
            await notifier.async_start()
        self.hass.services.async_call.reset_mock()
        self.zone.attributes["status"]["active_faults"] = []
        await notifier._process(self.zone)
        self.hass.services.async_call.assert_not_awaited()
        self.assertEqual(self.hass.saved, {})
        await notifier.async_stop()

    async def test_controller_hot_water_and_unknown_faults(self):
        self.entry.options = {"battery_notify_targets": ["service:mobile_app_phone"]}
        water = types.SimpleNamespace(
            entity_id="water_heater.hot_water", state="on",
            attributes={"friendly_name": "Hot Water", "status": {
                "dhw_id": "5", "activeFaults": [{"fault_type": "UnknownNewFault"}],
            }},
        )
        self.controller.attributes["status"]["activeSystemFaults"] = [
            {"faultType": "GatewayCommunicationLost"}
        ]
        self.hass.registry.async_get = lambda entity_id: types.SimpleNamespace(
            id=entity_id, platform="evohome", config_entry_id="entry",
        )
        self.hass.evo_entities[water.entity_id] = types.SimpleNamespace(
            _evo_tcs=self.hass.evo_entities[self.zone.entity_id]._evo_tcs, _evo_device=object(),
        )
        self.hass.states.async_all = lambda domain: (
            [self.zone, self.other_controller, self.controller] if domain == "climate" else [water]
        )
        notifier = self.module.BatteryNotifications(self.hass, self.entry)
        await notifier.async_start()
        messages = [call.args[2] for call in self.hass.services.async_call.await_args_list]
        self.assertEqual(len(messages), 3)
        self.assertEqual(messages[1]["title"], "⚠️ Communication Lost: Bank Farm Barn")
        self.assertIn("UnknownNewFault", messages[2]["message"])
        self.assertIn("Bank Farm Barn — Hot Water", messages[2]["title"])
        self.controller.attributes["status"]["activeSystemFaults"] = []
        water.attributes["status"]["activeFaults"] = []
        await notifier._process(self.controller)
        await notifier._process(water)
        self.assertEqual(self.hass.services.async_call.await_count, 5)
        await notifier.async_stop()

    async def test_invalid_fault_data_does_not_clear(self):
        self.entry.options = {"battery_notify_targets": ["service:mobile_app_phone"]}
        notifier = self.module.BatteryNotifications(self.hass, self.entry)
        await notifier.async_start()
        for value in (None, [{}], [{"faultType": ""}], "invalid"):
            self.zone.attributes["status"]["active_faults"] = value
            await notifier._process(self.zone)
        self.assertEqual(self.hass.services.async_call.await_count, 1)
        self.assertIn("source1", self.hass.saved)
        await notifier.async_stop()

    async def test_unknown_controller_uses_zone_without_guessing(self):
        self.hass.evo_entities[self.zone.entity_id]._evo_tcs = object()
        notifier = self.module.BatteryNotifications(self.hass, self.entry)
        with self.assertLogs(self.module._LOGGER, level="WARNING"):
            await notifier.async_start()
        self.assertEqual(
            self.hass.services.async_call.await_args_list[0].args[2]["title"],
            "🪫 Low Battery: Office",
        )
        await notifier.async_stop()

    async def test_identical_controller_objects_resolve_by_source_registry(self):
        self.hass.evo_entities[self.other_controller.entity_id]._evo_device = (
            self.hass.evo_entities[self.controller.entity_id]._evo_device
        )
        self.hass.registry.async_get = lambda entity_id: types.SimpleNamespace(
            id="source1",
            platform="other" if entity_id == self.other_controller.entity_id else "evohome",
            config_entry_id="entry",
        )
        notifier = self.module.BatteryNotifications(self.hass, self.entry)
        await notifier.async_start()
        self.assertEqual(
            self.hass.services.async_call.await_args_list[0].args[2]["title"],
            "🪫 Low Battery: Bank Farm Barn — Office",
        )
        await notifier.async_stop()

    async def test_ambiguous_controller_does_not_choose_a_house(self):
        self.hass.evo_entities[self.other_controller.entity_id]._evo_device = (
            self.hass.evo_entities[self.controller.entity_id]._evo_device
        )
        notifier = self.module.BatteryNotifications(self.hass, self.entry)
        with self.assertLogs(self.module._LOGGER, level="WARNING"):
            await notifier.async_start()
        self.assertEqual(
            self.hass.services.async_call.await_args_list[0].args[2]["title"],
            "🪫 Low Battery: Office",
        )
        await notifier.async_stop()


if __name__ == "__main__":
    unittest.main()
