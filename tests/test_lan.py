import asyncio
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from custom_components.life352_x83.errors import CannotConnectError
from custom_components.life352_x83.lan import LAN_PORT, X83LocalClient, local_device_fields
from custom_components.life352_x83.protocol import assemble_frame


class LanTransportTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.host = "192.168.1.55"
        self.fields = local_device_fields("00:11:22:33:44:55")
        self.client = X83LocalClient(self.host, self.fields, asyncio.Lock())

    def _state(self, fields=None, light=True):
        payload = bytearray(33)
        payload[0:3] = b"\x02\x5a\xa1"
        payload[3:5] = b"\x01\x01"
        payload[8] = 0 if light else 17
        payload[12:14] = (31).to_bytes(2, "big")
        return assemble_frame(bytes(payload), 10, fields or self.fields)

    async def test_read_uses_only_status_queries_and_rejects_other_devices(self):
        loop = asyncio.get_running_loop()
        with (
            mock.patch("custom_components.life352_x83.lan.socket.socket"),
            mock.patch.object(loop, "sock_sendto", new_callable=mock.AsyncMock) as send,
            mock.patch.object(loop, "sock_recvfrom", new_callable=mock.AsyncMock) as receive,
        ):
            receive.side_effect = [
                (self._state(), ("192.168.1.99", LAN_PORT)),
                (self._state(local_device_fields("66:77:88:99:aa:bb")), (self.host, LAN_PORT)),
                (self._state(), (self.host, LAN_PORT)),
            ]
            result = await self.client.async_read_state()
        self.assertEqual(result.pm25, 31)
        self.assertEqual(receive.await_count, 3)
        send.assert_awaited_once()
        self.assertEqual(send.call_args.args[1][16:], bytes.fromhex("01 a5 a0 50 50 00 00"))

    async def test_control_waits_for_matching_hardware_readback(self):
        loop = asyncio.get_running_loop()
        with (
            mock.patch("custom_components.life352_x83.lan.socket.socket"),
            mock.patch.object(loop, "sock_sendto", new_callable=mock.AsyncMock) as send,
            mock.patch.object(loop, "sock_recvfrom", new_callable=mock.AsyncMock) as receive,
        ):
            receive.side_effect = [
                (self._state(light=True), (self.host, LAN_PORT)),
                (self._state(light=False), (self.host, LAN_PORT)),
            ]
            result = await self.client.async_set_light(False)
        self.assertFalse(result.light)
        self.assertEqual(receive.await_count, 2)
        self.assertEqual(send.await_count, 2)

    async def test_read_timeout_is_bounded(self):
        loop = asyncio.get_running_loop()
        with (
            mock.patch("custom_components.life352_x83.lan.socket.socket"),
            mock.patch.object(loop, "sock_sendto", new_callable=mock.AsyncMock) as send,
            mock.patch.object(loop, "sock_recvfrom", side_effect=TimeoutError),
        ):
            with self.assertRaises(CannotConnectError):
                await self.client.async_read_state()
        self.assertEqual(send.await_count, 2)
