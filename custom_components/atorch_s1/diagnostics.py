"""Diagnostics: what the socket offers and sends."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.core import HomeAssistant

from .coordinator import AtorchConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: AtorchConfigEntry
) -> dict[str, Any]:
    """Return raw data for working out unknown parts of the protocol."""
    c = entry.runtime_data
    return {
        "connected_and_reading": c.last_update_success,
        "last_error": str(c.last_exception) if c.last_exception else None,
        "reading": asdict(c.data) if c.data else None,
        "output_state": c.output.state,
        "services": c.services,
        "commands": list(c.commands),
        "frames": list(c.frames),
        "raw_notifications": list(c.raw),
    }
