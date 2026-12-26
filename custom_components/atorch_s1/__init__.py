"""Atorch S1 Bluetooth socket integration."""

from __future__ import annotations

import voluptuous as vol

from homeassistant.const import Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import COMMAND_UUIDS, DOMAIN
from .coordinator import AtorchConfigEntry, AtorchCoordinator
from .protocol import build_command

PLATFORMS = [Platform.SENSOR, Platform.SWITCH]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

# Only button presses by number. Resets (1-5) must be sent as raw data on purpose.
BUTTONS = (0x11, 0x12, 0x31, 0x32)


def _hex(value: str) -> bytes:
    try:
        data = bytes.fromhex(value)
    except ValueError as err:
        raise vol.Invalid("Not valid hexadecimal") from err
    if not 1 <= len(data) <= 20:
        raise vol.Invalid("Must be 1 to 20 bytes")
    return data


SEND_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Exclusive("command", "what"): vol.All(vol.Coerce(int), vol.In(BUTTONS)),
            vol.Exclusive("data", "what"): vol.All(cv.string, _hex),
            vol.Optional("characteristic", default="ffe1"): vol.In(COMMAND_UUIDS),
        }
    ),
    cv.has_at_least_one_key("command", "data"),
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the send_command action."""

    async def send(call: ServiceCall) -> ServiceResponse:
        entries = hass.config_entries.async_loaded_entries(DOMAIN)
        if len(entries) != 1:
            raise ServiceValidationError("Exactly one Atorch S1 must be set up")
        payload = call.data.get("data") or build_command(call.data["command"])
        return await entries[0].runtime_data.async_send(
            payload, call.data["characteristic"]
        )

    hass.services.async_register(
        DOMAIN,
        "send_command",
        send,
        schema=SEND_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: AtorchConfigEntry) -> bool:
    """Set up the socket."""
    coordinator = AtorchCoordinator(hass, entry)
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_create_background_task(hass, coordinator.async_run(), "atorch_s1")
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AtorchConfigEntry) -> bool:
    """Unload; Home Assistant cancels the connection task."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
