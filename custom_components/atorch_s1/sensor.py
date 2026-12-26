"""Sensors for the Atorch S1 socket."""

from __future__ import annotations

from homeassistant.components.sensor import (
    SensorDeviceClass as DC,
    SensorEntity,
    SensorEntityDescription as Desc,
    SensorStateClass as SC,
)
from homeassistant.const import (
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfPower,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import AtorchConfigEntry, AtorchCoordinator

M = SC.MEASUREMENT
DIAG = EntityCategory.DIAGNOSTIC
SENSORS = (
    Desc(
        key="voltage",
        device_class=DC.VOLTAGE,
        state_class=M,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
    ),
    Desc(
        key="current",
        device_class=DC.CURRENT,
        state_class=M,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
    ),
    Desc(
        key="power",
        device_class=DC.POWER,
        state_class=M,
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    Desc(
        key="energy",
        device_class=DC.ENERGY,
        state_class=SC.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
        suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=3,
    ),
    Desc(
        key="frequency",
        device_class=DC.FREQUENCY,
        state_class=M,
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
    ),
    Desc(key="power_factor", device_class=DC.POWER_FACTOR, state_class=M),
    Desc(
        key="temperature",
        device_class=DC.TEMPERATURE,
        state_class=M,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        entity_category=DIAG,
    ),
    Desc(
        key="runtime",
        translation_key="runtime",
        device_class=DC.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        entity_category=DIAG,
        entity_registry_enabled_default=False,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AtorchConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors."""
    async_add_entities(AtorchSensor(entry.runtime_data, desc) for desc in SENSORS)


class AtorchSensor(CoordinatorEntity[AtorchCoordinator], SensorEntity):
    """One value from the report."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: AtorchCoordinator, description: Desc) -> None:
        """Initialise the sensor."""
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.address}_{description.key}"
        self._attr_device_info = coordinator.device_info

    @property
    def native_value(self) -> float | None:
        """Return the latest value."""
        data = self.coordinator.data
        return getattr(data, self.entity_description.key) if data else None
