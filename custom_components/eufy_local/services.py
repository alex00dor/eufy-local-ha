from __future__ import annotations

import voluptuous as vol

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import service

from .const import (
    BLOCKOUT_MODE_REPLACE,
    BLOCKOUT_MODES,
    DOMAIN,
    SERVICE_SET_DISABLED_SEGMENTS,
)

SET_DISABLED_SEGMENTS_SCHEMA = {
    vol.Optional("segments", default=""): vol.Any(
        None, str, int, [vol.Any(int, str)]
    ),
    vol.Optional("mode", default=BLOCKOUT_MODE_REPLACE): vol.In(BLOCKOUT_MODES),
}


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register integration-level entity services."""
    if hasattr(
        service, "async_register_platform_entity_service"
    ) and not hass.services.has_service(DOMAIN, SERVICE_SET_DISABLED_SEGMENTS):
        service.async_register_platform_entity_service(
            hass,
            DOMAIN,
            SERVICE_SET_DISABLED_SEGMENTS,
            entity_domain="light",
            schema=SET_DISABLED_SEGMENTS_SCHEMA,
            func="async_set_disabled_segments",
        )
