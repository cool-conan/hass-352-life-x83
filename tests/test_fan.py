import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HOME_ASSISTANT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HOME_ASSISTANT_DIR))

try:
    from homeassistant.components.fan import FanEntityFeature
    from homeassistant.core import HomeAssistant
    from homeassistant.exceptions import HomeAssistantError
except ImportError as error:
    raise unittest.SkipTest("Home Assistant is not installed") from error

from custom_components.life352_x83.coordinator import X83Coordinator
from custom_components.life352_x83.fan import X83AirPurifierFan
from custom_components.life352_x83.protocol import X83State


def _state(**changes) -> X83State:
    values = {
        "online": True,
        "power": True,
        "light": True,
        "child_lock": False,
        "mode": 1,
        "filter_type": 1,
        "speed": 3,
        "timer_hours": 0,
        "air_quality_level": 1,
        "pm25": 12,
    }
    values.update(changes)
    return X83State(**values)


class FanEntityTest(unittest.IsolatedAsyncioTestCase):
    def _entity(self, state: X83State):
        coordinator = SimpleNamespace(
            data=state,
            last_update_success=True,
            config_entry=SimpleNamespace(data={}),
            async_set_power=mock.AsyncMock(),
            async_set_mode=mock.AsyncMock(),
            async_set_manual_speed=mock.AsyncMock(),
        )
        entry = SimpleNamespace(entry_id="entry", unique_id="device")
        return X83AirPurifierFan(coordinator, entry), coordinator

    def test_state_and_capability_mapping(self):
        entity, coordinator = self._entity(_state())

        self.assertTrue(entity.is_on)
        self.assertEqual(entity.percentage, 50)
        self.assertEqual(entity.preset_mode, "auto")
        self.assertEqual(entity.speed_count, 6)
        self.assertEqual(entity.preset_modes, ["auto", "turbo", "sleep"])
        self.assertEqual(
            entity.supported_features,
            FanEntityFeature.SET_SPEED
            | FanEntityFeature.PRESET_MODE
            | FanEntityFeature.TURN_ON
            | FanEntityFeature.TURN_OFF,
        )

        for speed, percentage in enumerate((16, 33, 50, 66, 83, 100), start=1):
            with self.subTest(speed=speed):
                coordinator.data = _state(speed=speed)
                self.assertEqual(entity.percentage, percentage)

        for mode, preset in ((1, "auto"), (2, "turbo"), (3, "sleep"), (5, None)):
            with self.subTest(mode=mode):
                coordinator.data = _state(mode=mode)
                self.assertEqual(entity.preset_mode, preset)

        coordinator.data = _state(power=False, speed=6)
        self.assertFalse(entity.is_on)
        self.assertEqual(entity.percentage, 0)

    async def test_percentage_control_uses_off_or_manual_speed(self):
        entity, coordinator = self._entity(_state())

        await entity.async_set_percentage(0)
        coordinator.async_set_power.assert_awaited_once_with(False)
        coordinator.async_set_manual_speed.assert_not_awaited()

        expected_levels = {1: 1, 16: 1, 17: 2, 33: 2, 34: 3, 83: 5, 84: 6, 100: 6}
        for percentage, level in expected_levels.items():
            with self.subTest(percentage=percentage):
                coordinator.async_set_manual_speed.reset_mock()
                await entity.async_set_percentage(percentage)
                coordinator.async_set_manual_speed.assert_awaited_once_with(level)

    async def test_turn_on_prefers_preset_over_percentage(self):
        entity, coordinator = self._entity(_state(power=False))

        await entity.async_turn_on(percentage=83, preset_mode="sleep")

        coordinator.async_set_power.assert_awaited_once_with(True)
        coordinator.async_set_mode.assert_awaited_once_with(3)
        coordinator.async_set_manual_speed.assert_not_awaited()

        coordinator.data = _state(power=True)
        coordinator.async_set_power.reset_mock()
        coordinator.async_set_mode.reset_mock()
        await entity.async_turn_on(preset_mode="turbo")
        coordinator.async_set_power.assert_not_awaited()
        coordinator.async_set_mode.assert_awaited_once_with(2)

    async def test_turn_on_with_percentage_or_no_arguments(self):
        entity, coordinator = self._entity(_state(power=False))

        await entity.async_turn_on(percentage=50)
        coordinator.async_set_manual_speed.assert_awaited_once_with(3)
        coordinator.async_set_power.assert_not_awaited()

        coordinator.async_set_manual_speed.reset_mock()
        await entity.async_turn_on()
        coordinator.async_set_power.assert_awaited_once_with(True)
        coordinator.async_set_manual_speed.assert_not_awaited()

    async def test_set_preset_mode_uses_allowlisted_protocol_values(self):
        entity, coordinator = self._entity(_state())

        for preset, mode in (("auto", 1), ("turbo", 2), ("sleep", 3)):
            with self.subTest(preset=preset):
                coordinator.async_set_mode.reset_mock()
                await entity.async_set_preset_mode(preset)
                coordinator.async_set_mode.assert_awaited_once_with(mode)

    def test_fan_remains_available_with_last_trusted_state(self):
        entity, coordinator = self._entity(X83State.offline())
        coordinator.last_update_success = False

        self.assertTrue(entity.available)
        self.assertFalse(entity.is_on)


class ManualSpeedCoordinatorTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.hass = HomeAssistant(str(HOME_ASSISTANT_DIR))
        self.entry = SimpleNamespace(data={}, async_on_unload=lambda callback: None)

    async def test_manual_speed_runs_only_required_steps_in_order(self):
        initial = _state(power=False, mode=1, speed=1)
        powered = _state(power=True, mode=1, speed=1)
        manual = _state(power=True, mode=5, speed=1)
        final = _state(power=True, mode=5, speed=6)
        calls = []

        async def set_power(value):
            calls.append(("power", value))
            return powered

        async def set_mode(value):
            calls.append(("mode", value))
            return manual

        async def set_speed(value):
            calls.append(("speed", value))
            return final

        client = SimpleNamespace(
            async_set_power=set_power,
            async_set_mode=set_mode,
            async_set_speed=set_speed,
        )
        coordinator = X83Coordinator(self.hass, self.entry, client)
        coordinator.async_set_updated_data(initial)

        await coordinator.async_set_manual_speed(6)

        self.assertEqual(calls, [("power", True), ("mode", 5), ("speed", 6)])
        self.assertIs(coordinator.data, final)

        calls.clear()
        await coordinator.async_set_manual_speed(6)
        self.assertEqual(calls, [("speed", 6)])

    async def test_manual_speed_rejects_bool_and_out_of_range(self):
        client = SimpleNamespace(
            async_set_power=mock.AsyncMock(),
            async_set_mode=mock.AsyncMock(),
            async_set_speed=mock.AsyncMock(),
        )
        coordinator = X83Coordinator(self.hass, self.entry, client)
        coordinator.async_set_updated_data(_state())

        for value in (True, 0, 7):
            with self.subTest(value=value), self.assertRaises(HomeAssistantError):
                await coordinator.async_set_manual_speed(value)
        client.async_set_power.assert_not_awaited()
        client.async_set_mode.assert_not_awaited()
        client.async_set_speed.assert_not_awaited()

    async def test_manual_speed_stops_after_failed_intermediate_readback(self):
        powered = _state(power=True, mode=1, speed=1)
        client = SimpleNamespace(
            async_set_power=mock.AsyncMock(return_value=powered),
            async_set_mode=mock.AsyncMock(side_effect=HomeAssistantError("not confirmed")),
            async_set_speed=mock.AsyncMock(),
        )
        coordinator = X83Coordinator(self.hass, self.entry, client)
        coordinator.async_set_updated_data(_state(power=False, mode=1, speed=1))

        with self.assertRaisesRegex(HomeAssistantError, "not confirmed"):
            await coordinator.async_set_manual_speed(6)

        client.async_set_power.assert_awaited_once_with(True)
        client.async_set_mode.assert_awaited_once_with(5)
        client.async_set_speed.assert_not_awaited()
        self.assertIs(coordinator.data, powered)


if __name__ == "__main__":
    unittest.main()
