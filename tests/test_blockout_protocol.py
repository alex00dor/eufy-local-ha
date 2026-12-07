"""Unit tests for BLE protocol blockout parsing, writes, locking, and retries."""
from __future__ import annotations

import asyncio
import struct
import unittest

from tests._ha_stubs import FakeHomeAssistant, install_stubs

install_stubs()

from Crypto.Cipher import AES  # noqa: E402

from custom_components.eufy_local.ble import (  # noqa: E402
    EufyBLEController,
    EufyBLEError,
    EufyState,
    _frame,
    _parse_state,
    _tlvs,
)


def _encrypt_control_packet(
    controller: EufyBLEController, opcode: int, body: bytes
) -> bytes:
    assert controller.session_key is not None and controller.sn is not None
    encrypted = AES.new(
        controller.session_key, AES.MODE_CBC, iv=controller.sn
    ).encrypt(controller._pad(body))
    return _frame(1, 2, opcode | 0x4000, encrypted)


class FakeBleClient:
    is_connected = True
    mtu_size = 185

    async def disconnect(self) -> None:
        self.is_connected = False


class SimulatedControllerHarness:
    """Connects a real EufyBLEController to an in-memory simulated light."""

    def __init__(
        self,
        *,
        initial_segments: int = 20,
        initial_mask: int = 0,
        preload_state: bool = True,
        fail_writes: int = 0,
    ) -> None:
        self.hass = FakeHomeAssistant()
        self.controller = EufyBLEController(
            self.hass,
            "AA:BB:CC:DD:EE:FF",
            "T8L02ABC12345678",
            "0123456789abcdef0123456789abcdef01234567",
        )
        self.session_key = b"0123456789abcdef"
        self.controller.client = FakeBleClient()
        self.controller.session_key = self.session_key
        self.controller.session_key_ready.set()
        if preload_state:
            self.controller.state = EufyState(
                is_on=True,
                brightness=100,
                segments=initial_segments,
                blockout_mask=initial_mask,
            )

        self.device_segments = initial_segments
        self.device_mask = initial_mask
        self.fail_writes = fail_writes
        self.written_commands: list[tuple[int, dict[int, bytes]]] = []

        self.controller.async_ensure_connected = self._ensure_connected  # type: ignore[method-assign]
        self.controller._write = self._fake_write  # type: ignore[method-assign]

    async def _ensure_connected(self) -> None:
        if self.controller.client is None:
            self.controller.client = FakeBleClient()
        self.controller.client.is_connected = True
        self.controller.session_key = self.session_key
        self.controller.session_key_ready.set()

    async def _fake_write(self, packet: bytes) -> None:
        if self.fail_writes > 0:
            self.fail_writes -= 1
            raise OSError("Transient GATT write failure")

        opcode = struct.unpack(">H", packet[7:9])[0]
        assert opcode & 0x4000
        plaintext = self.controller._unpad(
            AES.new(self.session_key, AES.MODE_CBC, iv=self.controller.sn).decrypt(
                packet[9:-1]
            )
        )
        tlvs = _tlvs(plaintext)
        base_opcode = opcode & ~0x4000
        self.written_commands.append((base_opcode, tlvs))

        if base_opcode == 0x0201 and 0xA6 in tlvs:
            self.device_mask = int.from_bytes(tlvs[0xA6], "little")
        elif base_opcode == 0x0200:
            reply_body = (
                b"\x00"
                + bytes.fromhex("a10101")
                + bytes.fromhex("a20164")
                + bytes([0xA3, 0x02])
                + self.device_segments.to_bytes(2, "little")
                + bytes([0xA7, 0x10])
                + self.device_mask.to_bytes(16, "little")
                + bytes.fromhex("a90100")
            )
            notify_pkt = _encrypt_control_packet(self.controller, 0x0A00, reply_body)
            asyncio.get_running_loop().call_soon(
                self.controller._notification, None, bytearray(notify_pkt)
            )


class TestParseStateBlockout(unittest.TestCase):
    def test_parses_16_byte_a7_status_reply(self) -> None:
        body = (
            bytes.fromhex("a10101")
            + bytes.fromhex("a3021400")
            + bytes([0xA7, 0x10])
            + bytes.fromhex("000108")
            + bytes(13)
        )
        state = _parse_state(body, EufyState())
        self.assertEqual(state.segments, 20)
        self.assertEqual(state.blockout_mask, (1 << 8) | (1 << 19))

    def test_ignores_1_byte_a7_in_0204_report(self) -> None:
        prev = EufyState(is_on=True, segments=20, blockout_mask=0x0F)
        report = bytes.fromhex("a10101a20164a30114a70102")
        state = _parse_state(report, prev)
        self.assertEqual(state.blockout_mask, 0x0F)

    def test_preserves_blockout_mask_when_a7_absent(self) -> None:
        prev = EufyState(blockout_mask=0x55)
        state = _parse_state(bytes.fromhex("a10100"), prev)
        self.assertEqual(state.blockout_mask, 0x55)


class TestControllerBlockoutCommands(unittest.IsolatedAsyncioTestCase):
    async def test_set_blockout_mask_writes_a6_and_polls(self) -> None:
        harness = SimulatedControllerHarness(initial_segments=20, initial_mask=0)
        state = await harness.controller.async_set_blockout_mask(0x00080100)
        self.assertEqual(state.blockout_mask, 0x00080100)
        self.assertEqual(
            [(op, tlvs.get(0xA6)) for op, tlvs in harness.written_commands],
            [
                (0x0201, bytes.fromhex("000108")),
                (0x0200, None),
            ],
        )

    async def test_set_segment_disabled_and_enabled(self) -> None:
        harness = SimulatedControllerHarness(initial_segments=20, initial_mask=0)
        state = await harness.controller.async_set_segment_disabled(1, True)
        self.assertEqual(state.blockout_mask, 0b1)
        state = await harness.controller.async_set_segment_disabled(4, True)
        self.assertEqual(state.blockout_mask, 0b1001)
        state = await harness.controller.async_set_segment_disabled(1, False)
        self.assertEqual(state.blockout_mask, 0b1000)

    async def test_update_disabled_segments_modes(self) -> None:
        harness = SimulatedControllerHarness(initial_segments=20, initial_mask=0b0011)

        state = await harness.controller.async_update_disabled_segments(
            [3, 4], mode="disable"
        )
        self.assertEqual(state.blockout_mask, 0b1111)

        state = await harness.controller.async_update_disabled_segments(
            [2, 3], mode="enable"
        )
        self.assertEqual(state.blockout_mask, 0b1001)

        state = await harness.controller.async_update_disabled_segments(
            [9, 20], mode="replace"
        )
        self.assertEqual(state.blockout_mask, (1 << 8) | (1 << 19))

        # Empty list with disable/enable is a no-op (no BLE commands sent)
        written_before = len(harness.written_commands)
        state = await harness.controller.async_update_disabled_segments([], mode="disable")
        self.assertEqual(len(harness.written_commands), written_before)
        state = await harness.controller.async_update_disabled_segments([], mode="enable")
        self.assertEqual(len(harness.written_commands), written_before)

        # Empty list with replace clears everything
        state = await harness.controller.async_update_disabled_segments([], mode="replace")
        self.assertEqual(state.blockout_mask, 0)

    async def test_concurrent_segment_updates_serialize_without_lost_bits(self) -> None:
        harness = SimulatedControllerHarness(initial_segments=20, initial_mask=0)
        await asyncio.gather(
            harness.controller.async_set_segment_disabled(1, True),
            harness.controller.async_set_segment_disabled(2, True),
            harness.controller.async_set_segment_disabled(3, True),
            harness.controller.async_set_segment_disabled(4, True),
        )
        self.assertEqual(harness.controller.state.blockout_mask, 0b1111)
        self.assertEqual(harness.device_mask, 0b1111)

    async def test_fetches_status_first_when_state_unknown(self) -> None:
        harness = SimulatedControllerHarness(
            initial_segments=20,
            initial_mask=0b0010,
            preload_state=False,
        )
        state = await harness.controller.async_set_segment_disabled(3, True)
        self.assertEqual(state.blockout_mask, 0b0110)
        self.assertEqual(
            [op for op, _ in harness.written_commands],
            [0x0200, 0x0201, 0x0200],
        )

    async def test_retries_once_on_transient_write_error(self) -> None:
        harness = SimulatedControllerHarness(
            initial_segments=20, initial_mask=0, fail_writes=1
        )
        state = await harness.controller.async_set_segment_disabled(2, True)
        self.assertEqual(state.blockout_mask, 0b10)

    async def test_raises_eufy_ble_error_on_persistent_failure(self) -> None:
        harness = SimulatedControllerHarness(
            initial_segments=20, initial_mask=0, fail_writes=3
        )
        with self.assertRaises(EufyBLEError):
            await harness.controller.async_set_segment_disabled(2, True)

    async def test_controller_validation_errors(self) -> None:
        harness = SimulatedControllerHarness(initial_segments=20, initial_mask=0)
        with self.assertRaises(EufyBLEError):
            await harness.controller.async_set_blockout_mask(-1)
        with self.assertRaises(EufyBLEError):
            await harness.controller.async_set_blockout_mask(True)  # type: ignore[arg-type]
        with self.assertRaises(EufyBLEError):
            await harness.controller.async_set_segment_disabled(0, True)
        with self.assertRaises(EufyBLEError):
            await harness.controller.async_set_segment_disabled(21, True)
        with self.assertRaises(ValueError):
            await harness.controller.async_update_disabled_segments([1], mode="invalid")
        with self.assertRaises(ValueError):
            await harness.controller.async_update_disabled_segments([21], mode="replace")


if __name__ == "__main__":
    unittest.main()
