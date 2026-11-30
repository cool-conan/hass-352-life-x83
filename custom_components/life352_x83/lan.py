"""X83 UDP transport using the same device frames as the cloud transport."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import replace
import ipaddress
import socket

from .errors import CannotConnectError, ControlStateNotConfirmedError, ProtocolError
from .protocol import (
    DeviceProtocolFields,
    X83State,
    build_light_frame,
    build_mode_frame,
    build_power_frame,
    build_read_state_frame,
    build_speed_frame,
    parse_state_frame,
)

LAN_PORT = 11530
LAN_RESPONSE_TIMEOUT = 1.5
LAN_DEFAULT_AUTH_CODE = 0x0504


def local_device_fields(mac: str) -> DeviceProtocolFields:
    """Build the default X83 address for a newly configured local device."""
    try:
        address = bytes.fromhex(mac.strip().replace(":", "").replace("-", ""))
    except ValueError as error:
        raise ProtocolError("invalid X83 MAC address") from error
    fields = DeviceProtocolFields(address, 0xF1, 0x02, LAN_DEFAULT_AUTH_CODE)
    fields.validate()
    return fields


def local_host(host: str) -> str:
    """Accept IPv4 unicast addresses intended for the local network."""
    try:
        address = ipaddress.IPv4Address(host.strip())
    except ipaddress.AddressValueError as error:
        raise ProtocolError("invalid X83 IPv4 address") from error
    if not address.is_private or address.is_unspecified or address.is_loopback:
        raise ProtocolError("X83 must have a local IPv4 address")
    return str(address)


class X83LocalClient:
    """Serialize UDP exchanges through HA's fixed local receive port."""

    def __init__(
        self, host: str, fields: DeviceProtocolFields, socket_lock: asyncio.Lock
    ) -> None:
        self.host = local_host(host)
        self.fields = fields
        self._socket_lock = socket_lock
        self._index = 0

    def _next_index(self) -> int:
        self._index = (self._index + 1) & 0x7FFF
        return self._index

    async def async_read_state(self) -> X83State:
        return await self._exchange()

    async def async_set_power(self, value: bool) -> X83State:
        return await self._exchange(
            lambda index: build_power_frame(self.fields, value, index),
            lambda state: state.power is value,
        )

    async def async_set_mode(self, value: int) -> X83State:
        return await self._exchange(
            lambda index: build_mode_frame(self.fields, value, index),
            lambda state: state.mode == value,
        )

    async def async_set_speed(self, value: int) -> X83State:
        return await self._exchange(
            lambda index: build_speed_frame(self.fields, value, index),
            lambda state: state.speed == value,
        )

    async def async_set_light(self, value: bool) -> X83State:
        return await self._exchange(
            lambda index: build_light_frame(self.fields, value, index),
            lambda state: state.light is value,
        )

    async def _exchange(
        self,
        command: Callable[[int], bytes] | None = None,
        matches: Callable[[X83State], bool] | None = None,
    ) -> X83State:
        loop = asyncio.get_running_loop()
        target = (self.host, LAN_PORT)
        async with self._socket_lock:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
                udp.setblocking(False)
                try:
                    udp.bind(("0.0.0.0", LAN_PORT))
                except OSError as error:
                    raise CannotConnectError("X83 could not bind local UDP port 11530") from error
                try:
                    for attempt in range(2):
                        if command is not None:
                            frame = command(self._next_index())
                            # Some firmware accepts the zero-checksum LAN variant.
                            if attempt:
                                frame = frame[:-1] + b"\0"
                            await loop.sock_sendto(udp, frame, target)
                        await loop.sock_sendto(
                            udp, build_read_state_frame(self.fields, self._next_index()), target
                        )
                        try:
                            async with asyncio.timeout(LAN_RESPONSE_TIMEOUT):
                                while True:
                                    reply, peer = await loop.sock_recvfrom(udp, 1024)
                                    if peer[0] != self.host or len(reply) < 16:
                                        continue
                                    # The source IP and frame's MAC/model must match.
                                    # Use the auth field confirmed by the device for subsequent sends.
                                    fields = replace(
                                        self.fields, auth_code=int.from_bytes(reply[14:16], "big")
                                    )
                                    try:
                                        state = parse_state_frame(reply, fields)
                                    except ProtocolError:
                                        continue
                                    self.fields = fields
                                    if matches is None or matches(state):
                                        return state
                        except TimeoutError:
                            continue
                except OSError as error:
                    raise CannotConnectError("X83 local UDP exchange failed") from error
        if command is not None:
            raise ControlStateNotConfirmedError("X83 did not confirm the requested state over LAN")
        raise CannotConnectError("X83 did not return a local UDP state frame")

    async def async_close(self) -> None:
        """Each exchange owns and closes its own UDP socket."""
