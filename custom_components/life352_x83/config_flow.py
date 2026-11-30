"""UI configuration and explicit reauthentication for one shared X83 account."""

from __future__ import annotations

import asyncio
import hashlib
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.data_entry_flow import AbortFlow
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .auth import X83Authenticator
from .const import (
    CONF_AIR_TOKEN,
    CONF_CONNECTION,
    CONF_DEVICE_MAC,
    CONF_LAN_HOST,
    CONNECTION_CLOUD,
    CONNECTION_LAN,
    DOMAIN,
    INTEGRATION_NAME,
    LAN_SOCKET_LOCK,
)
from .credentials import load_legacy_private_key
from .errors import AuthenticationError, CannotConnectError, ProtocolError
from .lan import X83LocalClient, local_device_fields
from .protocol import DeviceProtocolFields
from .session import CONF_AUTO_RELOGIN, clear_renewal_delay, login_store


def _schema(default_account: str = "") -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_USERNAME, default=default_account): TextSelector(
                TextSelectorConfig(
                    type=TextSelectorType.TEL,
                    autocomplete="username",
                )
            ),
            vol.Required(CONF_PASSWORD): TextSelector(
                TextSelectorConfig(
                    type=TextSelectorType.PASSWORD,
                    autocomplete="current-password",
                )
            ),
        }
    )


def _unique_id(fields: DeviceProtocolFields) -> str:
    return hashlib.sha256(fields.anonymous_id()).hexdigest()


def _connection_schema(default: str) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_CONNECTION, default=default): SelectSelector(
                SelectSelectorConfig(
                    options=[CONNECTION_LAN, CONNECTION_CLOUD],
                    translation_key=CONF_CONNECTION,
                )
            )
        }
    )


def _lan_schema(host: str = "", mac: str | None = None) -> vol.Schema:
    fields: dict[Any, Any] = {vol.Required(CONF_LAN_HOST, default=host): str}
    if mac is not None:
        fields[vol.Required(CONF_DEVICE_MAC, default=mac)] = str
    return vol.Schema(fields)


async def _validate_lan(
    hass: Any, host: str, fields: DeviceProtocolFields
) -> X83LocalClient:
    client = X83LocalClient(
        host, fields, hass.data.setdefault(LAN_SOCKET_LOCK, asyncio.Lock())
    )
    await client.async_read_state()
    return client


async def _validate_cloud(
    hass: Any, user_input: dict[str, Any]
) -> tuple[str, DeviceProtocolFields]:
    private_key = await hass.async_add_executor_job(
        load_legacy_private_key, hass.config.config_dir
    )
    authenticator = X83Authenticator(async_get_clientsession(hass), private_key)
    return await authenticator.async_login_and_discover(
        user_input[CONF_USERNAME], user_input[CONF_PASSWORD]
    )


def _cloud_error(error: Exception) -> str:
    if isinstance(error, AuthenticationError):
        return "invalid_auth"
    if isinstance(error, CannotConnectError):
        return "cannot_connect"
    if isinstance(error, ProtocolError):
        if "private credential" in str(error):
            return "missing_private_credentials"
        return "invalid_device"
    return "unknown"


class X83ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Create a local or cloud entry for the same device."""

    VERSION = 1

    @staticmethod
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        return X83OptionsFlow()

    async def _async_validate(
        self, user_input: dict[str, Any]
    ) -> tuple[str, DeviceProtocolFields]:
        return await _validate_cloud(self.hass, user_input)

    @staticmethod
    def _entry_data(
        account: str,
        token: str,
        fields: DeviceProtocolFields,
    ) -> dict[str, Any]:
        return {
            CONF_USERNAME: account.strip(),
            CONF_AIR_TOKEN: token,
            **fields.entry_data(),
        }

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        if user_input is not None:
            if user_input[CONF_CONNECTION] == CONNECTION_LAN:
                return await self.async_step_lan()
            return await self.async_step_cloud()
        return self.async_show_form(
            step_id="user", data_schema=_connection_schema(CONNECTION_LAN)
        )

    async def _async_set_device(self, fields: DeviceProtocolFields) -> None:
        await self.async_set_unique_id(_unique_id(fields))
        self._abort_if_unique_id_configured()
        if any(
            entry.data.get(CONF_DEVICE_MAC) == fields.mac.hex()
            for entry in self._async_current_entries()
        ):
            raise AbortFlow("already_configured")

    async def async_step_lan(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                fields = local_device_fields(user_input[CONF_DEVICE_MAC])
                client = await _validate_lan(self.hass, user_input[CONF_LAN_HOST], fields)
            except CannotConnectError:
                errors["base"] = "cannot_connect_lan"
            except ProtocolError:
                errors["base"] = "invalid_lan_address"
            else:
                await self._async_set_device(client.fields)
                return self.async_create_entry(
                    title=INTEGRATION_NAME,
                    data={
                        CONF_CONNECTION: CONNECTION_LAN,
                        CONF_LAN_HOST: client.host,
                        **client.fields.entry_data(),
                    },
                )
        return self.async_show_form(
            step_id="lan", data_schema=_lan_schema(mac=""), errors=errors
        )

    async def async_step_cloud(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                token, fields = await self._async_validate(user_input)
            except Exception as error:  # Render a generic, non-secret error.
                errors["base"] = _cloud_error(error)
            else:
                await self._async_set_device(fields)
                return self.async_create_entry(
                    title=INTEGRATION_NAME,
                    data=self._entry_data(
                        user_input[CONF_USERNAME], token, fields
                    ),
                )
        return self.async_show_form(
            step_id="cloud", data_schema=_schema(), errors=errors
        )

    async def async_step_reauth(
        self, entry_data: dict[str, Any]
    ) -> config_entries.ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                token, fields = await self._async_validate(user_input)
                if entry.data.get(CONF_DEVICE_MAC) != fields.mac.hex():
                    errors["base"] = "wrong_device"
                else:
                    return self.async_update_reload_and_abort(
                        entry,
                        data_updates=self._entry_data(
                            user_input[CONF_USERNAME],
                            token,
                            fields,
                        ),
                    )
            except AuthenticationError:
                errors["base"] = "invalid_auth"
            except CannotConnectError:
                errors["base"] = "cannot_connect"
            except ProtocolError as error:
                if "private credential" in str(error):
                    errors["base"] = "missing_private_credentials"
                else:
                    errors["base"] = "invalid_device"
            except Exception:
                errors["base"] = "unknown"
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=_schema(str(entry.data.get(CONF_USERNAME, ""))),
            errors=errors,
        )


class X83OptionsFlow(config_entries.OptionsFlowWithReload):
    """Change the transport without replacing the existing device entry."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        if user_input is not None:
            if user_input[CONF_CONNECTION] == CONNECTION_LAN:
                return await self.async_step_lan()
            return await self.async_step_cloud()
        default = self.config_entry.options.get(CONF_CONNECTION, CONNECTION_LAN)
        return self.async_show_form(
            step_id="init", data_schema=_connection_schema(default)
        )

    async def async_step_lan(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        entry = self.config_entry
        host = entry.options.get(CONF_LAN_HOST, entry.data.get(CONF_LAN_HOST, ""))
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_LAN_HOST]
            try:
                fields = DeviceProtocolFields.from_entry_data(dict(entry.data))
                client = await _validate_lan(self.hass, host, fields)
            except CannotConnectError:
                errors["base"] = "cannot_connect_lan"
            except ProtocolError:
                errors["base"] = "invalid_lan_address"
            else:
                return self.async_create_entry(
                    title="",
                    data={
                        **entry.options,
                        CONF_CONNECTION: CONNECTION_LAN,
                        CONF_LAN_HOST: client.host,
                    },
                )
        return self.async_show_form(
            step_id="lan", data_schema=_lan_schema(host), errors=errors
        )

    async def async_step_cloud_login(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        entry = self.config_entry
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                token, fields = await _validate_cloud(self.hass, user_input)
            except Exception as error:
                errors["base"] = _cloud_error(error)
            else:
                if fields.mac.hex() != entry.data.get(CONF_DEVICE_MAC):
                    errors["base"] = "wrong_device"
                else:
                    self.hass.config_entries.async_update_entry(
                        entry,
                        data={
                            **entry.data,
                            **X83ConfigFlow._entry_data(
                                user_input[CONF_USERNAME], token, fields
                            ),
                        },
                    )
                    return self.async_create_entry(
                        title="",
                        data={**entry.options, CONF_CONNECTION: CONNECTION_CLOUD},
                    )
        return self.async_show_form(
            step_id="cloud_login",
            data_schema=_schema(str(entry.data.get(CONF_USERNAME, ""))),
            errors=errors,
        )

    async def async_step_cloud(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        entry = self.config_entry
        if not entry.data.get(CONF_USERNAME) or not entry.data.get(CONF_AIR_TOKEN):
            return await self.async_step_cloud_login()
        store = login_store(self.hass, entry)
        errors: dict[str, str] = {}
        if user_input is not None:
            enabled = user_input[CONF_AUTO_RELOGIN]
            password = user_input.get(CONF_PASSWORD)
            username = entry.data[CONF_USERNAME]
            if not enabled:
                await store.async_remove()
            elif password:
                await store.async_save(
                    {CONF_USERNAME: username, CONF_PASSWORD: password}
                )
            else:
                credentials = await store.async_load()
                if not credentials or credentials.get(CONF_USERNAME) != username:
                    errors[CONF_PASSWORD] = "password_required"
            if not errors:
                if password or not enabled:
                    clear_renewal_delay(self.hass, entry)
                return self.async_create_entry(
                    title="",
                    data={
                        **entry.options,
                        CONF_CONNECTION: CONNECTION_CLOUD,
                        CONF_AUTO_RELOGIN: enabled,
                    },
                )
        return self.async_show_form(
            step_id="cloud",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_AUTO_RELOGIN,
                        default=entry.options.get(CONF_AUTO_RELOGIN, False),
                    ): bool,
                    vol.Optional(CONF_PASSWORD): TextSelector(
                        TextSelectorConfig(
                            type=TextSelectorType.PASSWORD,
                            autocomplete="current-password",
                        )
                    ),
                }
            ),
            errors=errors,
        )
