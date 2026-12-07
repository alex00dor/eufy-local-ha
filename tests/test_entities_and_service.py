"""Unit tests for segment switches, disabled segments text entity, and action/service."""
from __future__ import annotations

import asyncio
from dataclasses import replace
import unittest

from tests._ha_stubs import (
    FakeConfigEntry,
    FakeHomeAssistant,
    FakePlatform,
    RegistryEntry,
    install_stubs,
    set_current_platform,
)

install_stubs()

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError  # noqa: E402
from homeassistant.helpers import service as ha_service  # noqa: E402

from custom_components.eufy_local import (  # noqa: E402
    ble as ble_mod,
    light as light_mod,
    services as services_mod,
    switch as switch_mod,
    text as text_mod,
)
from custom_components.eufy_local.ble import EufyBLEError, EufyState  # noqa: E402
from custom_components.eufy_local.const import (  # noqa: E402
    CONF_SERIAL_NUMBER,
    CONF_USER_ID,
    DOMAIN,
    SERVICE_SET_DISABLED_SEGMENTS,
)


class FakeController:
    def __init__(self, state: EufyState | None = None) -> None:
        self.state = state or EufyState()
        self._listeners: list = []
        self.raise_on_write: Exception | None = None
        self.calls: list[tuple] = []

    def async_subscribe(self, listener):
        self._listeners.append(listener)

        def _unsub() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _unsub

    def push_state(self, new_state: EufyState) -> None:
        self.state = new_state
        for listener in list(self._listeners):
            listener(self.state)

    async def async_set_segment_disabled(self, segment: int, disabled: bool) -> EufyState:
        self.calls.append(("set_segment_disabled", segment, disabled))
        if self.raise_on_write is not None:
            raise self.raise_on_write
        bit = 1 << (segment - 1)
        mask = self.state.blockout_mask or 0
        new_mask = (mask | bit) if disabled else (mask & ~bit)
        self.push_state(replace(self.state, blockout_mask=new_mask))
        return self.state

    async def async_update_disabled_segments(
        self, segments, *, mode: str = "replace"
    ) -> EufyState:
        seg_list = list(segments)
        self.calls.append(("update_disabled_segments", seg_list, mode))
        if self.raise_on_write is not None:
            raise self.raise_on_write
        if self.state.segments is not None and self.state.segments > 0:
            for seg in seg_list:
                if not 1 <= seg <= self.state.segments:
                    raise ValueError(f"Segment {seg} out of range (1..{self.state.segments})")
        target_mask = 0
        for seg in seg_list:
            target_mask |= 1 << (seg - 1)
        cur = self.state.blockout_mask or 0
        if mode == "replace":
            new_mask = target_mask
        elif mode == "disable":
            new_mask = cur | target_mask
        elif mode == "enable":
            new_mask = cur & ~target_mask
        else:
            raise ValueError(f"Invalid mode: {mode}")
        self.push_state(replace(self.state, blockout_mask=new_mask))
        return self.state

    async def async_request_status(self) -> EufyState:
        return self.state


def _make_entry(
    controller: FakeController, *, serial: str = "T8L02ABC12345678"
) -> FakeConfigEntry:
    return FakeConfigEntry(
        entry_id="entry-1",
        data={
            "address": "AA:BB:CC:DD:EE:FF",
            CONF_SERIAL_NUMBER: serial,
            CONF_USER_ID: "0123456789abcdef0123456789abcdef01234567",
        },
        runtime_data=controller,
    )


class _EntityAdder:
    def __init__(self) -> None:
        self.entities: list = []

    def __call__(self, new_entities, update_before_add: bool = False) -> None:
        loop = asyncio.get_running_loop()
        for ent in new_entities:
            self.entities.append(ent)
            if hasattr(ent, "async_added_to_hass"):
                loop.create_task(ent.async_added_to_hass())


class TestSegmentSwitches(unittest.IsolatedAsyncioTestCase):
    async def test_setup_with_known_segments_and_model_gating(self) -> None:
        hass = FakeHomeAssistant()
        ctrl = FakeController(EufyState(segments=4, blockout_mask=0b0101))
        entry = _make_entry(ctrl, serial="T8L20ABC12345678")

        added = _EntityAdder()
        await switch_mod.async_setup_entry(hass, entry, added)
        await asyncio.sleep(0)
        self.assertEqual(len(added.entities), 4)
        self.assertTrue(
            all(isinstance(ent, switch_mod.EufySegmentSwitch) for ent in added.entities)
        )
        # Segment 1 & 3 disabled -> OFF; 2 & 4 enabled -> ON
        self.assertFalse(added.entities[0].is_on)
        self.assertTrue(added.entities[1].is_on)
        self.assertFalse(added.entities[2].is_on)
        self.assertTrue(added.entities[3].is_on)
        self.assertEqual(added.entities[0].icon, "mdi:lightbulb-off-outline")
        self.assertEqual(added.entities[1].icon, "mdi:lightbulb-outline")

        # T8L02 includes EufyPowerEffectSwitch + segment switches
        ctrl_e22 = FakeController(EufyState(segments=2, blockout_mask=0))
        entry_e22 = _make_entry(ctrl_e22, serial="T8L02ABC12345678")
        added_e22 = _EntityAdder()
        await switch_mod.async_setup_entry(hass, entry_e22, added_e22)
        await asyncio.sleep(0)
        self.assertIsInstance(added_e22.entities[0], switch_mod.EufyPowerEffectSwitch)
        self.assertEqual(len(added_e22.entities), 3)

    async def test_delayed_discovery_and_expansion_and_shrinking(self) -> None:
        hass = FakeHomeAssistant()
        ctrl = FakeController(EufyState(segments=None, blockout_mask=None))
        entry = _make_entry(ctrl, serial="T8L10ABC12345678")

        added = _EntityAdder()
        await switch_mod.async_setup_entry(hass, entry, added)
        await asyncio.sleep(0)
        self.assertEqual(added.entities, [])

        # Segments arrive as 20
        ctrl.push_state(EufyState(segments=20, blockout_mask=0b0011))
        await asyncio.sleep(0)
        self.assertEqual(len(added.entities), 20)
        self.assertFalse(added.entities[0].is_on)
        self.assertFalse(added.entities[1].is_on)
        self.assertTrue(added.entities[2].is_on)
        self.assertTrue(all(ent.available for ent in added.entities))

        # String expands to 30 -> adds only 21..30
        ctrl.push_state(EufyState(segments=30, blockout_mask=0b0011))
        await asyncio.sleep(0)
        self.assertEqual(len(added.entities), 30)

        # String shrinks to 10 -> 1..10 available, 11..30 unavailable
        ctrl.push_state(EufyState(segments=10, blockout_mask=0b0011))
        self.assertTrue(all(ent.available for ent in added.entities[:10]))
        self.assertTrue(all(not ent.available for ent in added.entities[10:]))

        # Unplugged (0 segments) -> all unavailable
        ctrl.push_state(EufyState(segments=0, blockout_mask=0))
        self.assertTrue(all(not ent.available for ent in added.entities))

    async def test_restores_registered_segments_on_offline_startup(self) -> None:
        hass = FakeHomeAssistant()
        serial = "T8L02ABC12345678"
        for seg in range(1, 5):
            hass.entity_registry.add(
                "entry-1",
                RegistryEntry(
                    domain="switch",
                    unique_id=f"eufy_local_{serial}_segment_{seg}",
                    entity_id=f"switch.eufy_segment_{seg}",
                ),
            )
        ctrl = FakeController(EufyState(segments=None, blockout_mask=None))
        entry = _make_entry(ctrl, serial=serial)

        added = _EntityAdder()
        await switch_mod.async_setup_entry(hass, entry, added)
        await asyncio.sleep(0)
        seg_switches = [
            e for e in added.entities if isinstance(e, switch_mod.EufySegmentSwitch)
        ]
        self.assertEqual(len(seg_switches), 4)
        self.assertTrue(all(not e.available for e in seg_switches))

        ctrl.push_state(EufyState(segments=4, blockout_mask=0b1000))
        self.assertTrue(all(e.available for e in seg_switches))
        self.assertTrue(seg_switches[0].is_on)
        self.assertFalse(seg_switches[3].is_on)

    async def test_turn_on_turn_off_and_error_handling(self) -> None:
        hass = FakeHomeAssistant()
        ctrl = FakeController(EufyState(segments=4, blockout_mask=0))
        entry = _make_entry(ctrl, serial="T8L10ABC12345678")
        added = _EntityAdder()
        await switch_mod.async_setup_entry(hass, entry, added)
        await asyncio.sleep(0)
        seg2 = added.entities[1]

        await seg2.async_turn_off()
        self.assertFalse(seg2.is_on)
        self.assertEqual(ctrl.state.blockout_mask, 0b0010)

        await seg2.async_turn_on()
        self.assertTrue(seg2.is_on)
        self.assertEqual(ctrl.state.blockout_mask, 0)

        ctrl.raise_on_write = EufyBLEError("BLE offline")
        with self.assertRaises(HomeAssistantError):
            await seg2.async_turn_off()


class TestDisabledSegmentsTextAndBidirectionalSync(unittest.IsolatedAsyncioTestCase):
    async def test_text_entity_lifecycle_and_bidirectional_sync(self) -> None:
        hass = FakeHomeAssistant()
        ctrl = FakeController(EufyState(segments=None, blockout_mask=None))
        entry = _make_entry(ctrl, serial="T8L02ABC12345678")

        switches = _EntityAdder()
        await switch_mod.async_setup_entry(hass, entry, switches)

        texts = _EntityAdder()
        await text_mod.async_setup_entry(hass, entry, texts)
        await asyncio.sleep(0)
        text_ent: text_mod.EufyDisabledSegmentsText = texts.entities[0]

        self.assertEqual(text_ent.native_max, 255)
        self.assertFalse(text_ent.available)
        self.assertIsNone(text_ent.native_value)

        # Initial empty blockout mask -> value is "", available MUST be True
        ctrl.push_state(EufyState(segments=20, blockout_mask=0))
        await asyncio.sleep(0)
        self.assertTrue(text_ent.available)
        self.assertEqual(text_ent.native_value, "")
        self.assertEqual(
            text_ent.extra_state_attributes,
            {"disabled_segments": [], "disabled_count": 0, "total_segments": 20},
        )

        seg_switches = [
            sw for sw in switches.entities if isinstance(sw, switch_mod.EufySegmentSwitch)
        ]

        # Editing text entity updates switches
        await text_ent.async_set_value("1-4, 9, 20")
        self.assertEqual(text_ent.native_value, "1-4, 9, 20")
        self.assertEqual(
            text_ent.extra_state_attributes,
            {
                "disabled_segments": [1, 2, 3, 4, 9, 20],
                "disabled_count": 6,
                "total_segments": 20,
            },
        )
        self.assertFalse(seg_switches[0].is_on)
        self.assertFalse(seg_switches[3].is_on)
        self.assertTrue(seg_switches[4].is_on)
        self.assertFalse(seg_switches[8].is_on)
        self.assertFalse(seg_switches[19].is_on)

        # Toggling switch updates text entity
        await seg_switches[0].async_turn_on()
        self.assertEqual(text_ent.native_value, "2-4, 9, 20")

        # Empty string clears all disabled segments
        await text_ent.async_set_value("")
        self.assertEqual(text_ent.native_value, "")
        self.assertTrue(all(sw.is_on for sw in seg_switches))

    async def test_text_entity_errors(self) -> None:
        hass = FakeHomeAssistant()
        ctrl = FakeController(EufyState(segments=20, blockout_mask=0))
        entry = _make_entry(ctrl)
        texts: list = []
        await text_mod.async_setup_entry(hass, entry, texts.extend)
        text_ent: text_mod.EufyDisabledSegmentsText = texts[0]

        with self.assertRaises(ServiceValidationError):
            await text_ent.async_set_value("21")
        with self.assertRaises(ServiceValidationError):
            await text_ent.async_set_value("5-2")

        ctrl.raise_on_write = EufyBLEError("Disconnected")
        with self.assertRaises(HomeAssistantError):
            await text_ent.async_set_value("1-3")


class TestLightActionAndRegistration(unittest.IsolatedAsyncioTestCase):
    async def test_light_action_modes_and_errors(self) -> None:
        ctrl = FakeController(EufyState(segments=20, blockout_mask=0))
        entry = _make_entry(ctrl)
        light = light_mod.EufyLocalLight(entry)

        await light.async_set_disabled_segments("1-4, 9", mode="replace")
        self.assertEqual(ctrl.state.blockout_mask, 0b100001111)

        await light.async_set_disabled_segments([20], mode="disable")
        self.assertEqual(ctrl.state.blockout_mask, 0b100001111 | (1 << 19))

        await light.async_set_disabled_segments("2-3", mode="enable")
        self.assertEqual(ctrl.state.blockout_mask, 0b100001001 | (1 << 19))

        await light.async_set_disabled_segments(None, mode="replace")
        self.assertEqual(ctrl.state.blockout_mask, 0)

        with self.assertRaises(ServiceValidationError):
            await light.async_set_disabled_segments("1-25", mode="replace")

        ctrl.raise_on_write = EufyBLEError("Write error")
        with self.assertRaises(HomeAssistantError):
            await light.async_set_disabled_segments("1-2", mode="replace")

    async def test_service_registration_modern_and_legacy_fallback(self) -> None:
        hass = FakeHomeAssistant()
        services_mod.async_setup_services(hass)
        self.assertTrue(hass.services.has_service(DOMAIN, SERVICE_SET_DISABLED_SEGMENTS))

        # Legacy HA < 2025.10 fallback path when platform helper absent
        hass_legacy = FakeHomeAssistant()
        fake_platform = FakePlatform()
        set_current_platform(fake_platform)
        orig = ha_service.async_register_platform_entity_service
        try:
            delattr(ha_service, "async_register_platform_entity_service")
            services_mod.async_setup_services(hass_legacy)
            self.assertFalse(
                hass_legacy.services.has_service(DOMAIN, SERVICE_SET_DISABLED_SEGMENTS)
            )
            ctrl = FakeController(EufyState(segments=4, blockout_mask=0))
            entry = _make_entry(ctrl)
            await light_mod.async_setup_entry(hass_legacy, entry, lambda _ents, **kw: None)
            self.assertEqual(len(fake_platform.entity_services), 1)
            self.assertEqual(
                fake_platform.entity_services[0]["name"],
                SERVICE_SET_DISABLED_SEGMENTS,
            )
        finally:
            ha_service.async_register_platform_entity_service = orig


if __name__ == "__main__":
    unittest.main()
