"""Tests for possible HR92 reset detection and safe restoration."""

import asyncio
import importlib.util
import sys
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch

from test_setup import INTEGRATION


def load_guard():
    core = types.ModuleType("homeassistant.core")
    core.callback = lambda func: func
    const = types.ModuleType("homeassistant.const")
    const.UnitOfTemperature = types.SimpleNamespace(CELSIUS="°C", FAHRENHEIT="°F")
    exceptions = types.ModuleType("homeassistant.exceptions")
    exceptions.HomeAssistantError = type("HomeAssistantError", (Exception,), {})
    registry = types.ModuleType("homeassistant.helpers.entity_registry")
    registry.async_get = lambda hass: hass.registry
    event = types.ModuleType("homeassistant.helpers.event")
    event.TrackStates = lambda **kwargs: kwargs
    event.async_track_state_change_filtered = Mock(
        return_value=types.SimpleNamespace(async_remove=Mock())
    )
    package = types.ModuleType("evohome_plus_guard_test")
    package.__path__ = [str(INTEGRATION)]
    modules = {
        "homeassistant": types.ModuleType("homeassistant"),
        "homeassistant.core": core,
        "homeassistant.const": const,
        "homeassistant.exceptions": exceptions,
        "homeassistant.helpers": types.ModuleType("homeassistant.helpers"),
        "homeassistant.helpers.entity_registry": registry,
        "homeassistant.helpers.event": event,
        "evohome_plus_guard_test": package,
    }
    spec = importlib.util.spec_from_file_location(
        "evohome_plus_guard_test.hr92_guard", INTEGRATION / "hr92_guard.py"
    )
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, modules):
        sys.modules.pop("evohome_plus_guard_test.notifications", None)
        spec.loader.exec_module(module)
    module._SAFETY_SECONDS = 0
    module._VERIFY_SECONDS = 0.01
    module.test_error = exceptions.HomeAssistantError
    return module


def state(temp, *, preset="temporary", schedule=18, state_value="heat",
          context_id="event", user_id=None, parent_id=None):
    return types.SimpleNamespace(
        entity_id="climate.office", state=state_value,
        context=types.SimpleNamespace(id=context_id, user_id=user_id, parent_id=parent_id),
        attributes={"friendly_name": "Office", "temperature": temp, "preset_mode": preset,
                    "status": {"zone_id": "123", "setpoints": {"this_sp_temp": schedule}}},
    )


class HR92GuardTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.module = load_guard()
        self.old = state(18, preset="none", context_id="old")
        self.new = state(20)
        self.states = {"climate.office": self.new}
        self.source = types.SimpleNamespace(id="source1", platform="evohome")
        self.hass = types.SimpleNamespace(
            config=types.SimpleNamespace(units=types.SimpleNamespace(temperature_unit="°C")),
            states=types.SimpleNamespace(get=self.states.get),
            registry=types.SimpleNamespace(async_get=lambda entity_id: self.source),
            services=types.SimpleNamespace(
                async_call=AsyncMock(), has_service=lambda domain, service: True,
            ),
            async_create_task=asyncio.create_task,
        )
        self.entry = types.SimpleNamespace(options={
            "battery_notify_targets": ["service:mobile_app_phone"],
        })

    async def start(self):
        self.guard = self.module.HR92ResetGuard(self.hass, self.entry)
        await self.guard.async_start()

    def change(self, old=None, new=None):
        self.guard._changed(types.SimpleNamespace(data={
            "old_state": self.old if old is None else old,
            "new_state": self.new if new is None else new,
        }))

    async def finish(self):
        if self.guard.tasks:
            await asyncio.gather(*list(self.guard.tasks))

    async def test_detects_transition_and_notifies_without_changing_heat(self):
        await self.start()
        self.change()
        await self.finish()
        calls = self.hass.services.async_call.await_args_list
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].args[:2], ("notify", "mobile_app_phone"))
        self.assertIn("Possible Evohome HR92 reset: Office", calls[0].args[2]["title"])
        self.assertIn("scheduled for 18°C", calls[0].args[2]["message"])
        self.assertIn("no heating settings were changed", calls[0].args[2]["message"])
        await self.guard.async_stop()

    async def test_ignores_non_reset_transitions_and_other_integrations(self):
        await self.start()
        cases = [
            (state(18, state_value="unavailable"), self.new),
            (state(20), self.new),
            (self.old, state(21)),
            (self.old, state(20, preset="permanent")),
            (self.old, state(20, schedule=20)),
            (self.old, state(20, user_id="user")),
            (self.old, state(20, parent_id="parent")),
            (self.old, state(float("nan"))),
        ]
        for old, new in cases:
            self.change(old, new)
        self.source.platform = "other"
        self.change()
        self.assertFalse(self.guard.tasks)
        self.hass.services.async_call.assert_not_awaited()
        await self.guard.async_stop()

    async def test_missing_schedule_alerts_but_never_restores(self):
        self.entry.options["hr92_auto_restore"] = True
        self.new.attributes["status"]["setpoints"]["this_sp_temp"] = None
        await self.start()
        self.change()
        await self.finish()
        self.assertEqual(self.hass.services.async_call.await_count, 1)
        self.assertIn("No restoration will be attempted", self.hass.services.async_call.await_args.args[2]["message"])
        await self.guard.async_stop()

    async def test_converts_fahrenheit_climate_targets_before_detecting_reset(self):
        self.hass.config.units.temperature_unit = "°F"
        self.old = state(64.4, preset="none", context_id="old")
        self.new = state(68)
        self.states["climate.office"] = self.new
        await self.start()
        self.change()
        await self.finish()
        self.assertEqual(self.hass.services.async_call.await_count, 1)
        self.hass.services.async_call.reset_mock()
        self.change(state(19), state(20))
        self.assertFalse(self.guard.tasks)
        self.hass.services.async_call.assert_not_awaited()
        await self.guard.async_stop()

    async def test_restore_verifies_follow_schedule_and_notifies(self):
        self.entry.options["hr92_auto_restore"] = True
        async def service(domain, action, data, blocking):
            if domain == "climate":
                restored = state(18, preset="none", context_id="restored")
                self.states["climate.office"] = restored
                self.change(self.new, restored)
        self.hass.services.async_call.side_effect = service
        await self.start()
        self.change()
        await self.finish()
        calls = self.hass.services.async_call.await_args_list
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[1].args[:2], ("climate", "set_preset_mode"))
        self.assertEqual(calls[1].args[2]["preset_mode"], "none")
        self.assertIn("following its schedule", calls[2].args[2]["message"])
        await self.guard.async_stop()

    async def test_uses_shared_persistent_destination_and_logs_delivery_failure(self):
        self.entry.options["battery_persistent_notification"] = True
        async def service(domain, action, data, blocking):
            if domain == "notify":
                raise self.module.test_error("offline")
        self.hass.services.async_call.side_effect = service
        await self.start()
        with self.assertLogs(self.module._LOGGER, level="ERROR"):
            self.change()
            await self.finish()
        calls = self.hass.services.async_call.await_args_list
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1].args[:2], ("persistent_notification", "create"))
        await self.guard.async_stop()

    async def test_changed_context_or_schedule_prevents_restore(self):
        self.entry.options["hr92_auto_restore"] = True
        await self.start()
        for changed in (
            state(20, context_id="new-context"),
            state(20, schedule=19),
            state(20, state_value="unavailable"),
            state(19),
        ):
            self.states["climate.office"] = changed
            result = await self.guard._restore(self.new, 18, "Office")
            self.assertIn("No restoration was attempted", result)
        self.hass.services.async_call.assert_not_awaited()
        await self.guard.async_stop()

    async def test_unverified_or_failed_restore_is_not_reported_as_success(self):
        self.entry.options["hr92_auto_restore"] = True
        await self.start()
        self.change()
        await self.finish()
        self.assertIn("could not be verified", self.hass.services.async_call.await_args.args[2]["message"])
        self.hass.services.async_call.reset_mock()
        self.hass.services.async_call.side_effect = self.module.test_error("offline")
        with self.assertLogs(self.module._LOGGER, level="ERROR"):
            result = await self.guard._restore(self.new, 18, "Office")
        self.assertIn("request failed", result)
        await self.guard.async_stop()

    async def test_guard_requires_destination_and_stops_pending_work(self):
        self.entry.options = {}
        self.guard = self.module.HR92ResetGuard(self.hass, self.entry)
        with self.assertRaisesRegex(ValueError, "requires a notification destination"):
            await self.guard.async_start()
        self.entry.options = {"battery_persistent_notification": True, "hr92_auto_restore": True}
        await self.start()
        self.module._SAFETY_SECONDS = 60
        self.change()
        await asyncio.sleep(0)
        await self.guard.async_stop()
        calls = self.hass.services.async_call.await_args_list
        self.assertFalse(any(call.args[0] == "climate" for call in calls))
        self.assertTrue(self.guard.stopped)


if __name__ == "__main__":
    unittest.main()
