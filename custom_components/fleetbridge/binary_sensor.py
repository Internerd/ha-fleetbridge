"""Binary sensors per vehicle."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import FleetConfigEntry, VehicleCoordinator
from .entity import FleetEntity, async_track_vehicles
from .models import Vehicle

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class VehicleBinarySensorDescription(BinarySensorEntityDescription):
    """Describes a binary sensor."""

    value_fn: Callable[[Vehicle], bool | None]
    attributes_fn: Callable[[Vehicle], dict[str, Any]] | None = None


BINARY_SENSORS = (
    VehicleBinarySensorDescription(
        key="ignition",
        translation_key="ignition",
        value_fn=lambda vehicle: vehicle.ignition,
    ),
    VehicleBinarySensorDescription(
        key="standstill",
        translation_key="standstill",
        value_fn=lambda vehicle: vehicle.standstill,
    ),
    VehicleBinarySensorDescription(
        key="gps_valid",
        translation_key="gps_valid",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda vehicle: (
            None if vehicle.gps_status is None else vehicle.gps_status == "ok"
        ),
        attributes_fn=lambda vehicle: {"gps_status": vehicle.gps_status},
    ),
    VehicleBinarySensorDescription(
        key="private_trip",
        translation_key="private_trip",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda vehicle: vehicle.private_trip,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FleetConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the binary sensors."""
    coordinator = entry.runtime_data.vehicles
    async_track_vehicles(
        entry,
        async_add_entities,
        lambda vehicle: [
            VehicleBinarySensor(coordinator, vehicle, description)
            for description in BINARY_SENSORS
        ],
    )


class VehicleBinarySensor(FleetEntity[VehicleCoordinator], BinarySensorEntity):
    """A binary sensor fed by the object report."""

    entity_description: VehicleBinarySensorDescription

    @property
    def available(self) -> bool:
        """Return whether the vehicle is still in the account."""
        return super().available and self._uid in self.coordinator.data

    @property
    def is_on(self) -> bool | None:
        """Return the current state."""
        if (vehicle := self.coordinator.data.get(self._uid)) is None:
            return None
        return self.entity_description.value_fn(vehicle)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return additional details."""
        vehicle = self.coordinator.data.get(self._uid)
        if vehicle is None or self.entity_description.attributes_fn is None:
            return None
        return self.entity_description.attributes_fn(vehicle)
