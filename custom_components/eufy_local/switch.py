from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .ble import EufyBLEController, EufyBLEError, EufyState
from .const import CONF_SERIAL_NUMBER, DOMAIN
from .segments import MAX_SEGMENTS, is_segment_disabled

# Models whose controller plays the rainbow sweep (matched on the serial-number
# prefix). The E10 spotlights (T8L20) accept and report the setting too, but it
# changes nothing there and the eufy app doesn't offer it.
POWER_EFFECT_SERIAL_PREFIXES = ("T8L02",)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    controller: EufyBLEController = entry.runtime_data
    serial = entry.data[CONF_SERIAL_NUMBER]
    initial_entities: list[SwitchEntity] = []
    if serial.upper().startswith(POWER_EFFECT_SERIAL_PREFIXES):
        initial_entities.append(EufyPowerEffectSwitch(entry))

    created_segments: dict[int, EufySegmentSwitch] = {}
    prefix = f"eufy_local_{serial}_segment_"
    restored_segments: set[int] = set()
    ent_reg = er.async_get(hass)
    for reg_entry in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
        if reg_entry.domain == "switch" and reg_entry.unique_id.startswith(prefix):
            suffix = reg_entry.unique_id[len(prefix) :]
            if suffix.isascii() and suffix.isdigit():
                seg = int(suffix)
                if 1 <= seg <= MAX_SEGMENTS:
                    restored_segments.add(seg)

    known_count = min(controller.state.segments or 0, MAX_SEGMENTS)
    for seg in sorted(restored_segments | set(range(1, known_count + 1))):
        entity = EufySegmentSwitch(entry, seg)
        created_segments[seg] = entity
        initial_entities.append(entity)

    if initial_entities:
        async_add_entities(initial_entities)

    @callback
    def _async_sync_segments(state: EufyState) -> None:
        if state.segments is None or state.segments <= 0:
            return
        target_count = min(state.segments, MAX_SEGMENTS)
        new_entities: list[SwitchEntity] = []
        for seg in range(1, target_count + 1):
            if seg not in created_segments:
                entity = EufySegmentSwitch(entry, seg)
                created_segments[seg] = entity
                new_entities.append(entity)
        if new_entities:
            async_add_entities(new_entities)

    entry.async_on_unload(controller.async_subscribe(_async_sync_segments))


class EufyPowerEffectSwitch(SwitchEntity):
    """The rainbow sweep the controller plays when the lights switch on or off.

    A setting stored on the controller. Its value arrives with the light's
    status replies, which the light entity already polls for.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "power_effect"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:looks"
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry) -> None:
        self.controller: EufyBLEController = entry.runtime_data
        serial = entry.data[CONF_SERIAL_NUMBER]
        self._attr_unique_id = f"eufy_local_{serial}_power_effect"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, serial)})
        self._attr_is_on = self.controller.state.power_effect

    @property
    def available(self) -> bool:
        return self._attr_is_on is not None

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.controller.async_subscribe(self._handle_report))

    @callback
    def _handle_report(self, state: EufyState) -> None:
        if state.power_effect is not None and state.power_effect != self._attr_is_on:
            self._attr_is_on = state.power_effect
            self.async_write_ha_state()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_set(False)

    async def _async_set(self, enabled: bool) -> None:
        try:
            state = await self.controller.async_set_power_effect(enabled)
        except EufyBLEError as exc:
            raise HomeAssistantError(f"Failed to change the setting: {exc}") from exc
        if state.power_effect is not None:
            self._attr_is_on = state.power_effect
            self.async_write_ha_state()


class EufySegmentSwitch(SwitchEntity):
    """Enable (ON) or disable/block out (OFF) an individual light segment."""

    _attr_has_entity_name = True
    _attr_translation_key = "segment"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, segment: int) -> None:
        self.controller: EufyBLEController = entry.runtime_data
        self._segment = segment
        serial = entry.data[CONF_SERIAL_NUMBER]
        self._attr_unique_id = f"eufy_local_{serial}_segment_{segment}"
        self._attr_translation_placeholders = {"segment": str(segment)}
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, serial)})
        self._attr_is_on: bool | None = None
        self._attr_available = False
        self._apply_state(self.controller.state)

    @property
    def icon(self) -> str:
        if self._attr_is_on is False:
            return "mdi:lightbulb-off-outline"
        return "mdi:lightbulb-outline"

    def _apply_state(self, state: EufyState) -> bool:
        new_is_on = (
            None
            if state.blockout_mask is None
            else not is_segment_disabled(state.blockout_mask, self._segment)
        )
        new_available = new_is_on is not None and (
            state.segments is None or self._segment <= state.segments
        )
        changed = (
            new_is_on != self._attr_is_on
            or new_available != self._attr_available
        )
        self._attr_is_on = new_is_on
        self._attr_available = new_available
        return changed

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.controller.async_subscribe(self._handle_report))
        self._apply_state(self.controller.state)

    @callback
    def _handle_report(self, state: EufyState) -> None:
        if self._apply_state(state):
            self.async_write_ha_state()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_set_disabled(False)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_set_disabled(True)

    async def _async_set_disabled(self, disabled: bool) -> None:
        try:
            state = await self.controller.async_set_segment_disabled(
                self._segment, disabled
            )
        except EufyBLEError as exc:
            raise HomeAssistantError(
                f"Failed to update segment {self._segment}: {exc}"
            ) from exc
        self._apply_state(state)
        self.async_write_ha_state()
