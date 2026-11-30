"""Home Assistant lifecycle for the 352-life integration."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from .const import (
    CONF_AIR_TOKEN,
    CONF_CONNECTION,
    CONF_LAN_HOST,
    CONNECTION_CLOUD,
    CONNECTION_LAN,
    DOMAIN,
    LAN_SOCKET_LOCK,
    PLATFORMS,
)
from .protocol import DeviceProtocolFields

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: Any, entry: Any) -> bool:
    """Set up one X83 using its existing cloud session first."""
    from homeassistant.exceptions import (
        ConfigEntryAuthFailed,
        ConfigEntryNotReady,
        HomeAssistantError,
    )

    from .client import X83CloudClient, verified_tls_context
    from .coordinator import X83Coordinator
    from .errors import AuthenticationError, CannotConnectError, ProtocolError
    from .lan import X83LocalClient
    from .session import CONF_AUTO_RELOGIN, X83SessionRenewal, login_store

    try:
        fields = DeviceProtocolFields.from_entry_data(dict(entry.data))
    except (KeyError, AuthenticationError, ProtocolError) as error:
        raise ConfigEntryAuthFailed from error

    connection = entry.options.get(
        CONF_CONNECTION, entry.data.get(CONF_CONNECTION, CONNECTION_CLOUD)
    )
    if connection == CONNECTION_LAN:
        host = entry.options.get(CONF_LAN_HOST, entry.data.get(CONF_LAN_HOST, ""))
        client = X83LocalClient(
            host, fields, hass.data.setdefault(LAN_SOCKET_LOCK, asyncio.Lock())
        )
    else:
        renewal = X83SessionRenewal(hass, entry)
        if entry.options.get(CONF_AUTO_RELOGIN):
            try:
                await login_store(hass, entry).async_load()
            except (OSError, HomeAssistantError):
                _LOGGER.error("X83 saved login storage could not be secured")
        token = entry.data.get(CONF_AIR_TOKEN)
        if not isinstance(token, str) or not token:
            try:
                token = await renewal.async_renew()
            except AuthenticationError as error:
                raise ConfigEntryAuthFailed from error
            except CannotConnectError as error:
                raise ConfigEntryNotReady(str(error)) from error
        ssl_context = await hass.async_add_executor_job(verified_tls_context)
        client = X83CloudClient(
            token, fields, ssl_context=ssl_context, renew_session=renewal.async_renew
        )
    coordinator = X83Coordinator(hass, entry, client)
    setup_succeeded = False
    try:
        await coordinator.async_config_entry_first_refresh()
        hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        setup_succeeded = True
        _LOGGER.info("X83 integration loaded (%s)", connection)
        return True
    finally:
        if not setup_succeeded:
            await client.async_close()
            domain_data = hass.data.get(DOMAIN)
            if domain_data is not None:
                domain_data.pop(entry.entry_id, None)
                if not domain_data:
                    hass.data.pop(DOMAIN)


async def async_unload_entry(hass: Any, entry: Any) -> bool:
    """Unload platforms and close the single work-server stream."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        coordinator = hass.data[DOMAIN].pop(entry.entry_id)
        await coordinator.client.async_close()
        if not hass.data[DOMAIN]:
            hass.data.pop(DOMAIN)
    return unloaded


async def async_remove_entry(hass: Any, entry: Any) -> None:
    """Remove the saved password when this integration entry is removed."""
    from .session import clear_renewal_delay, login_store

    await login_store(hass, entry).async_remove()
    clear_renewal_delay(hass, entry)
