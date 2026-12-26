"""Output switch for the Atorch S1 socket."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import AtorchConfigEntry, AtorchCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AtorchConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the switch."""
    async_add_entities([AtorchSwitch(entry.runtime_data)])


class AtorchSwitch(CoordinatorEntity[AtorchCoordinator], SwitchEntity):
    """The output; its state is remembered, as the socket does not report it."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_device_class = SwitchDeviceClass.OUTLET

    def __init__(self, coordinator: AtorchCoordinator) -> None:
        """Initialise the switch."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_output"
        self._attr_device_info = coordinator.device_info

    @property
    def is_on(self) -> bool | None:
        """Return whether the output is on; None when it cannot be known."""
        return self.coordinator.output.state if self.coordinator.data else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Switch the output on."""
        await self.coordinator.async_set_output(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Switch the output off."""
        await self.coordinator.async_set_output(False)
