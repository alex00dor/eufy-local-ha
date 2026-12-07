from __future__ import annotations

from typing import Any

from homeassistant.components.text import TextEntity, TextMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .ble import EufyBLEController, EufyBLEError, EufyState
from .const import BLOCKOUT_MODE_REPLACE, CONF_SERIAL_NUMBER, DOMAIN
from .segments import (
    disabled_segments_from_mask,
    format_segment_ranges,
    parse_segment_spec,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([EufyDisabledSegmentsText(entry)])


class EufyDisabledSegmentsText(TextEntity):
    """Text entity showing and editing hardware-disabled (blocked-out) segments."""

    _attr_has_entity_name = True
    _attr_translation_key = "disabled_segments"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:led-strip-variant-off"
    _attr_mode = TextMode.TEXT
    _attr_native_min = 0
    _attr_native_max = 255
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry) -> None:
        self.controller: EufyBLEController = entry.runtime_data
        serial = entry.data[CONF_SERIAL_NUMBER]
        self._attr_unique_id = f"eufy_local_{serial}_disabled_segments"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, serial)})
        self._last_mask: int | None = None
        self._last_segments: int | None = None
        self._attr_native_value: str | None = None
        self._attr_extra_state_attributes: dict[str, Any] | None = None
        self._attr_available = False
        self._apply_state(self.controller.state)

    def _apply_state(self, state: EufyState) -> bool:
        if state.blockout_mask is None:
            new_value: str | None = None
            new_attrs: dict[str, Any] | None = None
            new_available = False
        else:
            disabled = disabled_segments_from_mask(
                state.blockout_mask, state.segments
            )
            formatted = format_segment_ranges(disabled)
            if len(formatted) > self._attr_native_max:
                formatted = formatted[: self._attr_native_max - 3] + "..."
            new_value = formatted
            new_attrs = {
                "disabled_segments": disabled,
                "disabled_count": len(disabled),
            }
            if state.segments is not None:
                new_attrs["total_segments"] = state.segments
            new_available = True

        changed = (
            state.blockout_mask != self._last_mask
            or state.segments != self._last_segments
            or new_value != self._attr_native_value
            or new_available != self._attr_available
        )
        self._last_mask = state.blockout_mask
        self._last_segments = state.segments
        self._attr_native_value = new_value
        self._attr_extra_state_attributes = new_attrs
        self._attr_available = new_available
        return changed

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.controller.async_subscribe(self._handle_report))
        self._apply_state(self.controller.state)

    @callback
    def _handle_report(self, state: EufyState) -> None:
        if self._apply_state(state):
            self.async_write_ha_state()

    async def async_set_value(self, value: str) -> None:
        try:
            segments = parse_segment_spec(
                value, max_segments=self.controller.state.segments
            )
            state = await self.controller.async_update_disabled_segments(
                segments, mode=BLOCKOUT_MODE_REPLACE
            )
        except ValueError as exc:
            raise ServiceValidationError(
                f"Invalid disabled segments '{value}': {exc}"
            ) from exc
        except EufyBLEError as exc:
            raise HomeAssistantError(
                f"Failed to set disabled segments: {exc}"
            ) from exc
        self._apply_state(state)
        self.async_write_ha_state()
