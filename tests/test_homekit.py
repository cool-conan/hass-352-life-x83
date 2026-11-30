import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HOME_ASSISTANT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HOME_ASSISTANT_DIR))

try:
    from pyhap.loader import get_loader

    from homeassistant.components.fan import FanEntityFeature
    from homeassistant.components.homekit import HomeKit, PM25_SENSOR
    from homeassistant.components.homekit.accessories import get_accessory
    from homeassistant.components.homekit.const import (
        CONF_LINKED_PM25_SENSOR,
        TYPE_AIR_PURIFIER,
    )
    from homeassistant.components.homekit.iidmanager import AccessoryIIDStorage
    from homeassistant.const import CONF_TYPE
    from homeassistant.core import HomeAssistant
except ImportError as error:
    raise unittest.SkipTest(
        "Home Assistant HomeKit requirements are not installed"
    ) from error

from custom_components.life352_x83.fan import X83AirPurifierFan
from custom_components.life352_x83.protocol import X83State


class HomeKitMappingTest(unittest.IsolatedAsyncioTestCase):
    async def test_fan_and_pm25_create_native_air_purifier_accessory(self):
        hass = HomeAssistant(str(HOME_ASSISTANT_DIR))
        state = X83State(
            online=True,
            power=True,
            light=True,
            child_lock=False,
            mode=1,
            filter_type=1,
            speed=3,
            timer_hours=0,
            air_quality_level=1,
            pm25=12,
        )
        coordinator = SimpleNamespace(
            data=state,
            last_update_success=True,
            config_entry=SimpleNamespace(data={}),
        )
        entry = SimpleNamespace(entry_id="entry", unique_id="device")
        entity = X83AirPurifierFan(coordinator, entry)
        attributes = {
            "friendly_name": "352-life X83 Air purifier",
            "supported_features": int(entity.supported_features),
            **entity.state_attributes,
            **entity.capability_attributes,
        }
        hass.states.async_set("fan.x83", "on", attributes)
        hass.states.async_set(
            "sensor.x83_pm25",
            "12",
            {"device_class": "pm25", "unit_of_measurement": "µg/m³"},
        )

        homekit = HomeKit(
            hass=hass,
            name="Test Bridge",
            port=21063,
            ip_address=None,
            entity_filter=SimpleNamespace(),
            exclude_accessory_mode=False,
            entity_config={},
            homekit_mode="bridge",
            advertise_ips=[],
            entry_id="homekit-entry",
            entry_title="Test Bridge",
        )
        homekit._async_configure_linked_sensors(
            SimpleNamespace(device_class=None, original_device_class=None),
            {PM25_SENSOR: "sensor.x83_pm25"},
            hass.states.get("fan.x83"),
        )
        config = homekit._config["fan.x83"]

        self.assertEqual(config[CONF_TYPE], TYPE_AIR_PURIFIER)
        self.assertEqual(config[CONF_LINKED_PM25_SENSOR], "sensor.x83_pm25")
        self.assertEqual(attributes["preset_modes"], ["auto", "turbo", "sleep"])
        self.assertEqual(
            attributes["supported_features"],
            int(
                FanEntityFeature.SET_SPEED
                | FanEntityFeature.PRESET_MODE
                | FanEntityFeature.TURN_ON
                | FanEntityFeature.TURN_OFF
            ),
        )

        iid_storage = AccessoryIIDStorage(hass, "homekit-entry")
        iid_storage.store = mock.MagicMock()
        driver = SimpleNamespace(
            iid_storage=iid_storage,
            loader=get_loader(),
            publish=mock.Mock(),
        )
        accessory = get_accessory(
            hass,
            driver,
            hass.states.get("fan.x83"),
            2,
            config,
        )

        self.assertEqual(type(accessory).__name__, "AirPurifier")
        self.assertEqual(accessory.auto_preset, "auto")
        self.assertEqual(set(accessory.preset_mode_chars), {"turbo", "sleep"})
        self.assertNotIn("manual", accessory.preset_mode_chars)
        self.assertIsNotNone(accessory.char_active)
        self.assertIsNotNone(accessory.char_current_air_purifier_state)
        self.assertIsNotNone(accessory.char_target_air_purifier_state)
        self.assertIsNotNone(accessory.char_speed)
        self.assertIsNotNone(accessory.char_pm25_density)
        self.assertIsNotNone(accessory.char_air_quality)


if __name__ == "__main__":
    unittest.main()
