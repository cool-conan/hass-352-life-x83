"""Private credential storage and bounded renewal of rejected sessions."""

from __future__ import annotations

import logging
import os
import stat
from pathlib import Path
from time import monotonic

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store

from .auth import X83Authenticator
from .const import CONF_AIR_TOKEN, DOMAIN
from .errors import Air352Error, AuthenticationError, CannotConnectError

CONF_AUTO_RELOGIN = "auto_relogin"
RENEWAL_INTERVAL = 15 * 60
REJECTED_PASSWORD_INTERVAL = 60 * 60
_RENEWAL_DEADLINES = f"{DOMAIN}_renewal_deadlines"
_LOGGER = logging.getLogger(__name__)


def _restrict_path(path: Path, *, directory: bool = False) -> bool:
    """Verify ownership and enforce permissions without following a symlink."""
    if directory:
        path.mkdir(mode=0o700, exist_ok=True)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    if directory:
        flags |= os.O_DIRECTORY
    try:
        descriptor = os.open(path, flags)
    except FileNotFoundError:
        if directory:
            raise
        return False
    try:
        file_stat = os.fstat(descriptor)
        expected_type = stat.S_ISDIR if directory else stat.S_ISREG
        if not expected_type(file_stat.st_mode) or file_stat.st_uid != os.geteuid():
            raise OSError("352 login storage has an unexpected type or owner")
        if not directory and file_stat.st_nlink != 1:
            raise OSError("352 login storage must not have additional hard links")
        mode = 0o700 if directory else 0o600
        if stat.S_IMODE(file_stat.st_mode) != mode:
            os.fchmod(descriptor, mode)
        if stat.S_IMODE(os.fstat(descriptor).st_mode) != mode:
            raise OSError("352 login storage permissions could not be restricted")
    finally:
        os.close(descriptor)
    return True


class X83LoginStore:
    """Store the account password in a restricted directory and migrate old files."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self._current = Store[dict[str, str]](
            hass, 1, f"{DOMAIN}_credentials/login.{entry.entry_id}",
            private=True, atomic_writes=True,
        )
        self._legacy = Store[dict[str, str]](
            hass, 1, f"{DOMAIN}.login.{entry.entry_id}", private=True
        )
        self._path = Path(self._current.path)
        self._legacy_path = Path(self._legacy.path)

    async def async_load(self) -> dict[str, str] | None:
        await self.hass.async_add_executor_job(self._prepare_directory)
        if await self.hass.async_add_executor_job(_restrict_path, self._path):
            credentials = await self._current.async_load()
            if credentials is not None:
                await self._legacy.async_remove()
            return credentials
        if not await self.hass.async_add_executor_job(_restrict_path, self._legacy_path):
            return None
        credentials = await self._legacy.async_load()
        if credentials is not None:
            await self.async_save(credentials)
            _LOGGER.info("X83 saved login moved to private storage")
        return credentials

    def _prepare_directory(self) -> None:
        _restrict_path(self._path.parent, directory=True)

    async def async_save(self, credentials: dict[str, str]) -> None:
        await self.hass.async_add_executor_job(self._prepare_directory)
        await self._current.async_save(credentials)
        if not await self.hass.async_add_executor_job(_restrict_path, self._path):
            raise OSError("352 login storage was not created")
        await self._legacy.async_remove()

    async def async_remove(self) -> None:
        await self.hass.async_add_executor_job(self._prepare_directory)
        await self._current.async_remove()
        await self._legacy.async_remove()


def login_store(hass: HomeAssistant, entry: ConfigEntry) -> X83LoginStore:
    return X83LoginStore(hass, entry)


def clear_renewal_delay(hass: HomeAssistant, entry: ConfigEntry) -> None:
    hass.data.get(_RENEWAL_DEADLINES, {}).pop(entry.entry_id, None)


class X83SessionRenewal:
    """Renew a rejected session with the user's explicitly saved credential."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry

    async def async_renew(self) -> str:
        if not self.entry.options.get(CONF_AUTO_RELOGIN):
            raise AuthenticationError("352 automatic sign-in is disabled")
        try:
            credentials = await login_store(self.hass, self.entry).async_load()
        except (OSError, HomeAssistantError) as error:
            raise CannotConnectError("352 saved login storage is inaccessible or insecure") from error
        username = self.entry.data.get(CONF_USERNAME)
        if not credentials or credentials.get(CONF_USERNAME) != username:
            raise AuthenticationError("352 automatic sign-in needs a password for this account")
        password = credentials.get(CONF_PASSWORD)
        if not isinstance(username, str) or not isinstance(password, str) or not password:
            raise AuthenticationError("352 automatic sign-in credentials are missing")
        now = monotonic()
        deadlines = self.hass.data.setdefault(_RENEWAL_DEADLINES, {})
        if now < deadlines.get(self.entry.entry_id, 0.0):
            raise CannotConnectError("352 automatic sign-in is waiting to retry")
        deadlines[self.entry.entry_id] = now + RENEWAL_INTERVAL
        authenticator = X83Authenticator(async_get_clientsession(self.hass))
        _LOGGER.info("X83 automatic sign-in started")
        try:
            token = await authenticator.async_login_for_token(username, password)
        except AuthenticationError as error:
            deadlines[self.entry.entry_id] = monotonic() + REJECTED_PASSWORD_INTERVAL
            _LOGGER.warning(
                "X83 automatic sign-in rejected; next attempt in at least %d minutes",
                REJECTED_PASSWORD_INTERVAL // 60,
            )
            raise CannotConnectError("352 rejected automatic sign-in; retry delayed") from error
        except Air352Error as error:
            deadlines[self.entry.entry_id] = monotonic() + RENEWAL_INTERVAL
            _LOGGER.warning(
                "X83 automatic sign-in failed (%s); next attempt in at least %d minutes",
                error,
                RENEWAL_INTERVAL // 60,
            )
            raise CannotConnectError("352 automatic sign-in will retry after a delay") from error
        self.hass.config_entries.async_update_entry(
            self.entry, data={**self.entry.data, CONF_AIR_TOKEN: token}
        )
        _LOGGER.info("X83 automatic sign-in received and saved a new session")
        return token
