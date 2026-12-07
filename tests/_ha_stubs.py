"""Lightweight Home Assistant / BLE / Crypto stubs for standalone unit testing."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, StrEnum
from pathlib import Path
import sys
import types
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


class _FakeCBC:
    def __init__(self, key: bytes, iv: bytes) -> None:
        if len(key) not in (16, 24, 32):
            raise ValueError("Invalid AES key length")
        if len(iv) != 16:
            raise ValueError("Invalid AES IV length")
        self._key = key
        self._iv = iv

    def encrypt(self, data: bytes) -> bytes:
        if len(data) % 16 != 0:
            raise ValueError("Data must be padded to 16 bytes")
        out = bytearray()
        prev = self._iv
        for offset in range(0, len(data), 16):
            block = data[offset : offset + 16]
            cipher_block = bytes(
                block[i] ^ prev[i] ^ self._key[i % len(self._key)]
                for i in range(16)
            )
            out.extend(cipher_block)
            prev = cipher_block
        return bytes(out)

    def decrypt(self, data: bytes) -> bytes:
        if len(data) % 16 != 0:
            raise ValueError("Ciphertext must be multiple of 16 bytes")
        out = bytearray()
        prev = self._iv
        for offset in range(0, len(data), 16):
            cipher_block = data[offset : offset + 16]
            plain_block = bytes(
                cipher_block[i] ^ prev[i] ^ self._key[i % len(self._key)]
                for i in range(16)
            )
            out.extend(plain_block)
            prev = cipher_block
        return bytes(out)


def _install_crypto_stub() -> None:
    try:
        import Crypto.Cipher.AES  # noqa: F401
        return
    except ImportError:
        pass

    crypto_mod = types.ModuleType("Crypto")
    cipher_mod = types.ModuleType("Crypto.Cipher")
    aes_mod = types.ModuleType("Crypto.Cipher.AES")
    aes_mod.MODE_CBC = 2
    aes_mod.new = lambda key, mode, iv=b"\x00" * 16: _FakeCBC(key, iv)
    cipher_mod.AES = aes_mod
    crypto_mod.Cipher = cipher_mod
    sys.modules["Crypto"] = crypto_mod
    sys.modules["Crypto.Cipher"] = cipher_mod
    sys.modules["Crypto.Cipher.AES"] = aes_mod


def _install_bleak_stubs() -> None:
    if "bleak" not in sys.modules:
        bleak_mod = types.ModuleType("bleak")

        class BleakClient:
            is_connected = False
            mtu_size = 185

        bleak_mod.BleakClient = BleakClient
        sys.modules["bleak"] = bleak_mod

    if "bleak_retry_connector" not in sys.modules:
        brc_mod = types.ModuleType("bleak_retry_connector")

        class BleakClientWithServiceCache:
            pass

        async def establish_connection(*args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("establish_connection stub")

        brc_mod.BleakClientWithServiceCache = BleakClientWithServiceCache
        brc_mod.establish_connection = establish_connection
        sys.modules["bleak_retry_connector"] = brc_mod


def _install_voluptuous_stub() -> None:
    try:
        import voluptuous  # noqa: F401
        return
    except ImportError:
        pass

    vol_mod = types.ModuleType("voluptuous")

    class Invalid(Exception):
        pass

    class Schema:
        def __init__(self, schema: Any) -> None:
            self.schema = schema

        def __call__(self, data: Any) -> Any:
            return data

    class _Marker:
        def __init__(self, key: Any, default: Any = None) -> None:
            self.schema = key
            self.default = default

        def __hash__(self) -> int:
            return hash(self.schema)

        def __eq__(self, other: object) -> bool:
            return getattr(other, "schema", other) == self.schema

    class Required(_Marker):
        pass

    class Optional(_Marker):
        pass

    def All(*validators: Any) -> Any:
        def _validate(value: Any) -> Any:
            for validator in validators:
                value = validator(value)
            return value

        return _validate

    def Coerce(tp: type) -> Any:
        return lambda value: tp(value)

    def Range(min: Any = None, max: Any = None) -> Any:  # noqa: A002
        def _validate(value: Any) -> Any:
            if min is not None and value < min:
                raise Invalid(f"{value} < {min}")
            if max is not None and value > max:
                raise Invalid(f"{value} > {max}")
            return value

        return _validate

    def AnyValidator(*validators: Any) -> Any:
        return lambda value: value

    def In(container: Any) -> Any:
        def _validate(value: Any) -> Any:
            if value not in container:
                raise Invalid(f"{value!r} not in {container!r}")
            return value

        return _validate

    vol_mod.Invalid = Invalid
    vol_mod.Schema = Schema
    vol_mod.Required = Required
    vol_mod.Optional = Optional
    vol_mod.All = All
    vol_mod.Coerce = Coerce
    vol_mod.Range = Range
    vol_mod.Any = AnyValidator
    vol_mod.In = In
    sys.modules["voluptuous"] = vol_mod


@dataclass
class RegistryEntry:
    domain: str
    unique_id: str
    entity_id: str = ""
    config_entry_id: str = ""


class FakeEntityRegistry:
    def __init__(self) -> None:
        self.entries: dict[str, list[RegistryEntry]] = {}

    def add(self, config_entry_id: str, entry: RegistryEntry) -> None:
        entry.config_entry_id = config_entry_id
        self.entries.setdefault(config_entry_id, []).append(entry)


class FakeServiceRegistry:
    def __init__(self) -> None:
        self.services: dict[tuple[str, str], dict[str, Any]] = {}

    def has_service(self, domain: str, service_name: str) -> bool:
        return (domain, service_name) in self.services

    def async_register(
        self,
        domain: str,
        service_name: str,
        service_func: Any,
        schema: Any = None,
    ) -> None:
        self.services[(domain, service_name)] = {
            "kind": "service",
            "func": service_func,
            "schema": schema,
        }


class FakeConfigEntries:
    def __init__(self) -> None:
        self._entries: dict[str, list[Any]] = {}

    def async_entries(self, domain: str) -> list[Any]:
        return list(self._entries.get(domain, []))

    async def async_forward_entry_setups(self, entry: Any, platforms: list[str]) -> None:
        return None

    async def async_unload_platforms(self, entry: Any, platforms: list[str]) -> bool:
        return True

    async def async_reload(self, entry_id: str) -> None:
        return None

    async def async_remove(self, entry_id: str) -> None:
        return None


class FakeHomeAssistant:
    def __init__(self) -> None:
        self.services = FakeServiceRegistry()
        self.config_entries = FakeConfigEntries()
        self.data: dict[str, Any] = {}
        self.entity_registry = FakeEntityRegistry()
        self.tasks: list[Any] = []

    def async_create_task(self, coro: Any) -> Any:
        self.tasks.append(coro)
        return coro


@dataclass
class FakeConfigEntry:
    entry_id: str = "entry-1"
    data: dict[str, Any] = field(default_factory=dict)
    options: dict[str, Any] = field(default_factory=dict)
    title: str = "Eufy Light"
    runtime_data: Any = None
    _unload_callbacks: list[Any] = field(default_factory=list)

    def async_on_unload(self, func: Any) -> None:
        self._unload_callbacks.append(func)

    def add_update_listener(self, func: Any) -> Any:
        return lambda: None


class FakePlatform:
    def __init__(self) -> None:
        self.entity_services: list[dict[str, Any]] = []

    def async_register_entity_service(
        self, name: str, schema: Any, func: Any
    ) -> None:
        self.entity_services.append(
            {"name": name, "schema": schema, "func": func}
        )


_CURRENT_PLATFORM = FakePlatform()


def set_current_platform(platform: FakePlatform) -> None:
    global _CURRENT_PLATFORM
    _CURRENT_PLATFORM = platform


def _install_homeassistant_stubs() -> None:
    try:
        import homeassistant  # noqa: F401
        return
    except ImportError:
        pass

    ha_mod = types.ModuleType("homeassistant")
    core_mod = types.ModuleType("homeassistant.core")
    const_mod = types.ModuleType("homeassistant.const")
    exceptions_mod = types.ModuleType("homeassistant.exceptions")
    config_entries_mod = types.ModuleType("homeassistant.config_entries")
    components_mod = types.ModuleType("homeassistant.components")
    bluetooth_mod = types.ModuleType("homeassistant.components.bluetooth")
    light_mod = types.ModuleType("homeassistant.components.light")
    switch_mod = types.ModuleType("homeassistant.components.switch")
    sensor_mod = types.ModuleType("homeassistant.components.sensor")
    text_mod = types.ModuleType("homeassistant.components.text")
    helpers_mod = types.ModuleType("homeassistant.helpers")
    cv_mod = types.ModuleType("homeassistant.helpers.config_validation")
    dr_mod = types.ModuleType("homeassistant.helpers.device_registry")
    ep_mod = types.ModuleType("homeassistant.helpers.entity_platform")
    er_mod = types.ModuleType("homeassistant.helpers.entity_registry")
    service_mod = types.ModuleType("homeassistant.helpers.service")
    typing_mod = types.ModuleType("homeassistant.helpers.typing")

    # homeassistant.core
    core_mod.CALLBACK_TYPE = Any
    core_mod.HomeAssistant = FakeHomeAssistant

    class ServiceCall:
        def __init__(self, data: dict[str, Any] | None = None) -> None:
            self.data = data or {}

    core_mod.ServiceCall = ServiceCall
    core_mod.callback = lambda fn: fn

    # homeassistant.const
    class EntityCategory(StrEnum):
        CONFIG = "config"
        DIAGNOSTIC = "diagnostic"

    const_mod.CONF_ADDRESS = "address"
    const_mod.EntityCategory = EntityCategory

    # homeassistant.exceptions
    class HomeAssistantError(Exception):
        pass

    class ServiceValidationError(HomeAssistantError):
        pass

    exceptions_mod.HomeAssistantError = HomeAssistantError
    exceptions_mod.ServiceValidationError = ServiceValidationError

    # homeassistant.config_entries
    config_entries_mod.ConfigEntry = FakeConfigEntry

    # homeassistant.components.bluetooth
    bluetooth_mod.async_ble_device_from_address = lambda hass, address, connectable=True: None

    class _BaseEntity:
        _attr_has_entity_name: bool = False
        _attr_name: str | None = None
        _attr_unique_id: str | None = None
        _attr_available: bool = True
        _attr_icon: str | None = None
        _attr_entity_category: EntityCategory | None = None
        _attr_should_poll: bool = True
        _attr_device_info: Any = None
        _attr_translation_key: str | None = None
        _attr_translation_placeholders: dict[str, str] | None = None
        _attr_extra_state_attributes: dict[str, Any] | None = None

        def __init__(self) -> None:
            pass

        @property
        def available(self) -> bool:
            return self._attr_available

        @property
        def icon(self) -> str | None:
            return self._attr_icon

        @property
        def unique_id(self) -> str | None:
            return self._attr_unique_id

        @property
        def extra_state_attributes(self) -> dict[str, Any] | None:
            return self._attr_extra_state_attributes

        def async_on_remove(self, func: Any) -> None:
            callbacks = getattr(self, "_remove_callbacks", None)
            if callbacks is None:
                callbacks = []
                self._remove_callbacks = callbacks
            callbacks.append(func)

        def async_write_ha_state(self) -> None:
            count = getattr(self, "write_count", 0)
            self.write_count = count + 1

    # homeassistant.components.light
    class ColorMode(StrEnum):
        RGB = "rgb"
        RGBWW = "rgbww"

    class LightEntityFeature(int, Enum):
        EFFECT = 4

    class LightEntity(_BaseEntity):
        _attr_is_on: bool | None = None
        _attr_brightness: int | None = None
        _attr_effect: str | None = None

        @property
        def is_on(self) -> bool | None:
            return self._attr_is_on

    light_mod.ATTR_BRIGHTNESS = "brightness"
    light_mod.ATTR_EFFECT = "effect"
    light_mod.ATTR_RGB_COLOR = "rgb_color"
    light_mod.ATTR_RGBWW_COLOR = "rgbww_color"
    light_mod.ColorMode = ColorMode
    light_mod.LightEntity = LightEntity
    light_mod.LightEntityFeature = LightEntityFeature

    # homeassistant.components.switch
    class SwitchEntity(_BaseEntity):
        _attr_is_on: bool | None = None

        @property
        def is_on(self) -> bool | None:
            return self._attr_is_on

    switch_mod.SwitchEntity = SwitchEntity

    # homeassistant.components.sensor
    class SensorStateClass(StrEnum):
        MEASUREMENT = "measurement"

    class SensorEntity(_BaseEntity):
        _attr_native_value: Any = None

    sensor_mod.SensorEntity = SensorEntity
    sensor_mod.SensorStateClass = SensorStateClass

    # homeassistant.components.text
    class TextMode(StrEnum):
        TEXT = "text"
        PASSWORD = "password"

    class TextEntity(_BaseEntity):
        _attr_native_value: str | None = None
        _attr_native_min: int = 0
        _attr_native_max: int = 100
        _attr_mode: TextMode = TextMode.TEXT

        @property
        def native_value(self) -> str | None:
            return self._attr_native_value

        @property
        def native_min(self) -> int:
            return self._attr_native_min

        @property
        def native_max(self) -> int:
            return self._attr_native_max

    text_mod.TextEntity = TextEntity
    text_mod.TextMode = TextMode

    # homeassistant.helpers
    cv_mod.config_entry_only_config_schema = lambda domain: (lambda cfg: cfg)

    dr_mod.CONNECTION_BLUETOOTH = "bluetooth"

    class DeviceEntry:
        identifiers: set[tuple[str, str]] = set()

    class DeviceInfo(dict):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__(**kwargs)

    dr_mod.DeviceEntry = DeviceEntry
    dr_mod.DeviceInfo = DeviceInfo

    ep_mod.AddEntitiesCallback = Any
    ep_mod.async_get_current_platform = lambda: _CURRENT_PLATFORM

    er_mod.async_get = lambda hass: hass.entity_registry
    er_mod.async_entries_for_config_entry = (
        lambda reg, entry_id: list(reg.entries.get(entry_id, []))
    )

    def async_register_platform_entity_service(
        hass: FakeHomeAssistant,
        domain: str,
        service_name: str,
        *,
        entity_domain: str,
        schema: Any,
        func: Any,
    ) -> None:
        hass.services.services[(domain, service_name)] = {
            "kind": "platform_entity",
            "entity_domain": entity_domain,
            "schema": schema,
            "func": func,
        }

    service_mod.async_register_platform_entity_service = (
        async_register_platform_entity_service
    )

    typing_mod.ConfigType = dict[str, Any]

    ha_mod.core = core_mod
    ha_mod.const = const_mod
    ha_mod.exceptions = exceptions_mod
    ha_mod.config_entries = config_entries_mod
    ha_mod.components = components_mod
    ha_mod.helpers = helpers_mod
    components_mod.bluetooth = bluetooth_mod
    components_mod.light = light_mod
    components_mod.switch = switch_mod
    components_mod.sensor = sensor_mod
    components_mod.text = text_mod
    helpers_mod.config_validation = cv_mod
    helpers_mod.device_registry = dr_mod
    helpers_mod.entity_platform = ep_mod
    helpers_mod.entity_registry = er_mod
    helpers_mod.service = service_mod
    helpers_mod.typing = typing_mod

    for name, mod in (
        ("homeassistant", ha_mod),
        ("homeassistant.core", core_mod),
        ("homeassistant.const", const_mod),
        ("homeassistant.exceptions", exceptions_mod),
        ("homeassistant.config_entries", config_entries_mod),
        ("homeassistant.components", components_mod),
        ("homeassistant.components.bluetooth", bluetooth_mod),
        ("homeassistant.components.light", light_mod),
        ("homeassistant.components.switch", switch_mod),
        ("homeassistant.components.sensor", sensor_mod),
        ("homeassistant.components.text", text_mod),
        ("homeassistant.helpers", helpers_mod),
        ("homeassistant.helpers.config_validation", cv_mod),
        ("homeassistant.helpers.device_registry", dr_mod),
        ("homeassistant.helpers.entity_platform", ep_mod),
        ("homeassistant.helpers.entity_registry", er_mod),
        ("homeassistant.helpers.service", service_mod),
        ("homeassistant.helpers.typing", typing_mod),
    ):
        sys.modules[name] = mod


def install_stubs() -> None:
    _install_crypto_stub()
    _install_bleak_stubs()
    _install_voluptuous_stub()
    _install_homeassistant_stubs()
