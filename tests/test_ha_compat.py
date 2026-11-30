import sys
import json
import stat
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock

HOME_ASSISTANT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HOME_ASSISTANT_DIR))

try:
    from homeassistant import loader
    from homeassistant.components.fan import FanEntityFeature
    from homeassistant.const import EntityCategory
    from homeassistant.core import HomeAssistant
    from homeassistant.data_entry_flow import FlowResultType
    from homeassistant.exceptions import HomeAssistantError
    from homeassistant.helpers.selector import TextSelector, TextSelectorType
except ImportError as error:
    raise unittest.SkipTest("Home Assistant is not installed") from error

import custom_components.life352_x83 as integration_module
from custom_components.life352_x83 import binary_sensor, fan, sensor, switch
from custom_components.life352_x83.config_flow import X83ConfigFlow, X83OptionsFlow, _schema
from custom_components.life352_x83.const import DOMAIN, PLATFORMS
from custom_components.life352_x83.coordinator import X83Coordinator
from custom_components.life352_x83.errors import AuthenticationError, CannotConnectError
from custom_components.life352_x83.protocol import X83State
from custom_components.life352_x83.session import X83SessionRenewal, login_store


class HomeAssistantCompatibilityTest(unittest.IsolatedAsyncioTestCase):
    async def test_ha_loader_imports_component_and_all_platforms(self):
        self.assertEqual(DOMAIN, "life352_x83")
        hass = HomeAssistant(str(HOME_ASSISTANT_DIR))
        loader.async_setup(hass)
        integration = await loader.async_get_integration(hass, DOMAIN)
        component = await integration.async_get_component()
        platforms = await integration.async_get_platforms(PLATFORMS)

        self.assertEqual(component.__name__, "custom_components.life352_x83")
        self.assertEqual(set(platforms), set(PLATFORMS))
        self.assertEqual(integration.name, "352-life")
        self.assertEqual(str(integration.version), "1.0.0")
        self.assertTrue(integration.has_branding)
        self.assertEqual(X83ConfigFlow.VERSION, 1)
        self.assertTrue(X83ConfigFlow.async_supports_options_flow(mock.sentinel.entry))

    async def test_login_form_uses_supported_phone_and_password_selectors(self):
        schema = _schema()
        fields = {
            marker.schema: validator for marker, validator in schema.schema.items()
        }

        self.assertIsInstance(fields["username"], TextSelector)
        self.assertEqual(fields["username"].config["type"], TextSelectorType.TEL)
        self.assertIsInstance(fields["password"], TextSelector)
        self.assertEqual(
            fields["password"].config["type"], TextSelectorType.PASSWORD
        )

        flow = X83ConfigFlow()
        result = await flow.async_step_user()
        self.assertEqual(result["type"], FlowResultType.FORM)
        self.assertEqual(result["step_id"], "user")
        [(choice, _)] = result["data_schema"].schema.items()
        self.assertEqual(choice.default(), "lan")
        self.assertEqual(
            (await flow.async_step_user({"connection": "lan"}))["step_id"],
            "lan",
        )
        self.assertEqual(
            (await flow.async_step_user({"connection": "cloud"}))["step_id"],
            "cloud",
        )

    async def test_platform_setup_creates_entities_and_offline_is_representable(self):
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
        hass = SimpleNamespace(data={DOMAIN: {entry.entry_id: coordinator}})
        entities = []

        await fan.async_setup_entry(hass, entry, entities.extend)
        await switch.async_setup_entry(hass, entry, entities.extend)
        await sensor.async_setup_entry(hass, entry, entities.extend)
        await binary_sensor.async_setup_entry(hass, entry, entities.extend)

        self.assertEqual(len(entities), 4)
        self.assertTrue(entities[0].is_on)
        self.assertTrue(entities[0].available)
        self.assertEqual(entities[0].percentage, 50)
        self.assertEqual(entities[0].preset_mode, "auto")
        self.assertEqual(entities[0].speed_count, 6)
        self.assertEqual(entities[0].preset_modes, ["auto", "turbo", "sleep"])
        self.assertEqual(
            entities[0].supported_features,
            FanEntityFeature.SET_SPEED
            | FanEntityFeature.PRESET_MODE
            | FanEntityFeature.TURN_ON
            | FanEntityFeature.TURN_OFF,
        )
        self.assertTrue(entities[1].is_on)
        self.assertEqual(entities[2].native_value, 12)
        self.assertTrue(entities[3].is_on)
        self.assertEqual(entities[3].entity_category, EntityCategory.DIAGNOSTIC)
        self.assertTrue(
            all(entity.device_info == entities[0].device_info for entity in entities)
        )

        coordinator.data = X83State.offline()
        self.assertTrue(entities[0].available)
        for entity in entities[1:3]:
            self.assertFalse(entity.available)
        self.assertTrue(entities[3].available)
        self.assertFalse(entities[3].is_on)

    async def test_options_do_not_save_password_in_config_entry(self):
        flow = X83OptionsFlow()
        flow.hass = SimpleNamespace(data={})
        entry = SimpleNamespace(
            options={}, data={"username": "member", "air_token": "fixture"}, entry_id="entry"
        )
        store = SimpleNamespace(async_save=mock.AsyncMock(), async_remove=mock.AsyncMock())
        with (
            mock.patch.object(X83OptionsFlow, "config_entry", entry),
            mock.patch("custom_components.life352_x83.config_flow.login_store", return_value=store),
        ):
            result = await flow.async_step_cloud({"auto_relogin": True, "password": "fixture"})
            self.assertEqual(result["data"], {"auto_relogin": True, "connection": "cloud"})
            store.async_save.assert_awaited_once_with(
                {"username": "member", "password": "fixture"}
            )
            await flow.async_step_cloud({"auto_relogin": False})
            store.async_remove.assert_awaited_once()

    async def test_existing_entry_switches_to_lan_via_options_without_replacing_it(self):
        flow = X83OptionsFlow()
        flow.hass = SimpleNamespace(data={})
        entry = SimpleNamespace(
            options={"auto_relogin": True},
            data={
                "username": "member",
                "air_token": "fixture",
                "device_mac": "001122334455",
                "company_code": 0xF1,
                "device_type": 2,
                "auth_code": 0x0504,
            },
            entry_id="entry",
            unique_id="existing-device-id",
        )
        with (
            mock.patch.object(X83OptionsFlow, "config_entry", entry),
            mock.patch("custom_components.life352_x83.config_flow._validate_lan") as validate,
        ):
            validate.return_value.host = "192.168.1.55"
            choice = await flow.async_step_init()
            [(marker, _)] = choice["data_schema"].schema.items()
            self.assertEqual(marker.default(), "lan")
            self.assertEqual(
                (await flow.async_step_init({"connection": "lan"}))["step_id"],
                "lan",
            )
            result = await flow.async_step_lan({"lan_host": "192.168.1.55"})
        self.assertEqual(result["data"], {
            "auto_relogin": True, "connection": "lan", "lan_host": "192.168.1.55"
        })
        self.assertEqual(entry.unique_id, "existing-device-id")
        self.assertEqual(entry.data["air_token"], "fixture")

    async def test_local_entry_setup_needs_no_cloud_credentials(self):
        entry = SimpleNamespace(
            entry_id="entry",
            options={},
            data={
                "connection": "lan",
                "lan_host": "192.168.1.55",
                "device_mac": "001122334455",
                "company_code": 0xF1,
                "device_type": 2,
                "auth_code": 0x0504,
            },
        )
        hass = SimpleNamespace(
            data={},
            config_entries=SimpleNamespace(async_forward_entry_setups=mock.AsyncMock()),
        )
        with (
            mock.patch("custom_components.life352_x83.lan.X83LocalClient") as local,
            mock.patch("custom_components.life352_x83.client.X83CloudClient") as cloud,
            mock.patch("custom_components.life352_x83.coordinator.X83Coordinator") as coordinator,
        ):
            coordinator.return_value.async_config_entry_first_refresh = mock.AsyncMock()
            self.assertTrue(await integration_module.async_setup_entry(hass, entry))
        local.assert_called_once()
        self.assertEqual(local.call_args.args[0], "192.168.1.55")
        cloud.assert_not_called()
        self.assertIs(hass.data[DOMAIN]["entry"], coordinator.return_value)

    async def test_renewal_updates_token_and_limits_attempts_across_reloads(self):
        config_entries = SimpleNamespace(async_update_entry=mock.Mock())
        hass = SimpleNamespace(data={}, config_entries=config_entries)
        entry = SimpleNamespace(
            entry_id="entry", options={"auto_relogin": True},
            data={"username": "member", "air_token": "old", "device_type": 2},
        )
        store = SimpleNamespace(
            async_load=mock.AsyncMock(return_value={"username": "member", "password": "fixture"})
        )
        module = "custom_components.life352_x83.session"
        with (
            mock.patch(f"{module}.login_store", return_value=store),
            mock.patch(f"{module}.async_get_clientsession"),
            mock.patch(f"{module}.X83Authenticator") as authenticator,
        ):
            login = authenticator.return_value.async_login_for_token = mock.AsyncMock(
                return_value="new"
            )
            self.assertEqual(await X83SessionRenewal(hass, entry).async_renew(), "new")
            with self.assertRaisesRegex(CannotConnectError, "waiting to retry"):
                await X83SessionRenewal(hass, entry).async_renew()
            login.assert_awaited_once_with("member", "fixture")
            config_entries.async_update_entry.assert_called_once_with(
                entry, data={**entry.data, "air_token": "new"}
            )

    async def test_existing_password_migrates_to_restricted_storage(self):
        with TemporaryDirectory() as directory:
            root = Path(directory) / ".storage"
            root.mkdir()
            legacy = root / "life352_x83.login.entry"
            credentials = {"username": "shared", "password": "fixture"}
            legacy.write_text(json.dumps({
                "key": "life352_x83.login.entry", "version": 1,
                "minor_version": 1, "data": credentials,
            }))
            legacy.chmod(0o777)
            hass = HomeAssistant(directory)
            store = login_store(hass, SimpleNamespace(entry_id="entry"))
            self.assertEqual(await store.async_load(), credentials)
            restricted = root / "life352_x83_credentials"
            password_file = restricted / "login.entry"
            self.assertEqual(stat.S_IMODE(restricted.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(password_file.stat().st_mode), 0o600)
            self.assertFalse(legacy.exists())
            self.assertEqual(await store.async_load(), credentials)
            await store.async_remove()
            self.assertFalse(password_file.exists())

    async def test_fan_stays_available_after_refresh_failure(self):
        coordinator = SimpleNamespace(
            data=X83State.offline(),
            last_update_success=False,
            config_entry=SimpleNamespace(data={}),
        )
        entry = SimpleNamespace(entry_id="entry", unique_id="device")
        entity = fan.X83AirPurifierFan(coordinator, entry)

        self.assertTrue(entity.available)
        self.assertFalse(entity.is_on)

    async def test_all_controls_use_client_readback(self):
        hass = HomeAssistant(str(HOME_ASSISTANT_DIR))
        entry = SimpleNamespace(data={}, async_on_unload=lambda callback: None)
        initial = X83State(
            online=True,
            power=True,
            light=True,
            child_lock=False,
            mode=1,
            filter_type=1,
            speed=1,
            timer_hours=0,
            air_quality_level=1,
            pm25=12,
        )
        power_state = X83State(**{**initial.__dict__, "power": False})
        mode_state = X83State(**{**initial.__dict__, "mode": 2})
        speed_state = X83State(**{**initial.__dict__, "speed": 2})
        light_state = X83State(**{**initial.__dict__, "light": False})
        client = SimpleNamespace(
            async_set_power=mock.AsyncMock(return_value=power_state),
            async_set_mode=mock.AsyncMock(return_value=mode_state),
            async_set_speed=mock.AsyncMock(return_value=speed_state),
            async_set_light=mock.AsyncMock(return_value=light_state),
        )
        coordinator = X83Coordinator(hass, entry, client)
        coordinator.async_set_updated_data(initial)

        for method_name, client_method, expected, returned_state in (
            ("async_set_power", client.async_set_power, False, power_state),
            ("async_set_mode", client.async_set_mode, 2, mode_state),
            ("async_set_speed", client.async_set_speed, 2, speed_state),
            ("async_set_light", client.async_set_light, False, light_state),
        ):
            with self.subTest(method=method_name):
                await getattr(coordinator, method_name)(expected)

                client_method.assert_awaited_once_with(expected)
                self.assertIs(coordinator.data, returned_state)

    async def test_control_auth_failure_starts_reauth_immediately(self):
        hass = HomeAssistant(str(HOME_ASSISTANT_DIR))
        entry = SimpleNamespace(
            async_on_unload=lambda callback: None,
            async_start_reauth=mock.Mock(),
        )
        client = SimpleNamespace(
            async_set_power=mock.AsyncMock(side_effect=AuthenticationError("rejected"))
        )
        coordinator = X83Coordinator(hass, entry, client)

        with self.assertRaisesRegex(HomeAssistantError, "Reauthenticate"):
            await coordinator.async_set_power(True)

        entry.async_start_reauth.assert_called_once_with(hass)

    async def test_setup_failure_closes_client_and_removes_coordinator(self):
        fake_client = SimpleNamespace(async_close=mock.AsyncMock())
        fake_coordinator = SimpleNamespace(
            async_config_entry_first_refresh=mock.AsyncMock()
        )
        config_entries = SimpleNamespace(
            async_update_entry=mock.Mock(),
            async_forward_entry_setups=mock.AsyncMock(
                side_effect=ImportError("platform failed")
            ),
        )
        hass = SimpleNamespace(
            data={},
            config_entries=config_entries,
            async_add_executor_job=mock.AsyncMock(return_value=mock.sentinel.ssl_context),
        )
        entry = SimpleNamespace(
            entry_id="entry",
            title="352-life",
            options={},
            data={
                "air_token": "token",
                "device_mac": "001122334455",
                "company_code": 0xF1,
                "device_type": 0x02,
                "auth_code": 0x1234,
            },
        )

        with mock.patch(
            "custom_components.life352_x83.client.X83CloudClient",
            return_value=fake_client,
        ), mock.patch(
            "custom_components.life352_x83.coordinator.X83Coordinator",
            return_value=fake_coordinator,
        ), self.assertRaisesRegex(ImportError, "platform failed"):
            await integration_module.async_setup_entry(hass, entry)

        fake_client.async_close.assert_awaited_once()
        self.assertNotIn(DOMAIN, hass.data)

    async def test_setup_success_keeps_client(self):
        fake_client = SimpleNamespace(async_close=mock.AsyncMock())
        fake_coordinator = SimpleNamespace(
            async_config_entry_first_refresh=mock.AsyncMock()
        )
        config_entries = SimpleNamespace(
            async_update_entry=mock.Mock(),
            async_forward_entry_setups=mock.AsyncMock(),
        )
        hass = SimpleNamespace(
            data={},
            config_entries=config_entries,
            async_add_executor_job=mock.AsyncMock(return_value=mock.sentinel.ssl_context),
        )
        entry = SimpleNamespace(
            entry_id="entry",
            title="352-life",
            options={},
            data={
                "air_token": "token",
                "device_mac": "001122334455",
                "company_code": 0xF1,
                "device_type": 0x02,
                "auth_code": 0x1234,
            },
        )

        with mock.patch(
            "custom_components.life352_x83.client.X83CloudClient",
            return_value=fake_client,
        ) as create_client, mock.patch(
            "custom_components.life352_x83.coordinator.X83Coordinator",
            return_value=fake_coordinator,
        ):
            result = await integration_module.async_setup_entry(hass, entry)

        self.assertTrue(result)
        self.assertIs(hass.data[DOMAIN][entry.entry_id], fake_coordinator)
        fake_client.async_close.assert_not_awaited()
        hass.async_add_executor_job.assert_awaited_once()
        self.assertIs(
            create_client.call_args.kwargs["ssl_context"], mock.sentinel.ssl_context
        )
        config_entries.async_update_entry.assert_not_called()


if __name__ == "__main__":
    unittest.main()
