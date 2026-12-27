"""Device tracker per vehicle."""

from __future__ import annotations

from typing import Any

from homeassistant.components.device_tracker import SourceType, TrackerEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import FleetConfigEntry, VehicleCoordinator
from .entity import FleetEntity, async_track_vehicles

PARALLEL_UPDATES = 0

TRACKER = EntityDescription(key="tracker", translation_key="vehicle", name=None)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FleetConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create one tracker per vehicle."""
    coordinator = entry.runtime_data.vehicles
    async_track_vehicles(
        entry,
        async_add_entities,
        lambda vehicle: [VehicleTracker(coordinator, vehicle, TRACKER)],
    )


class VehicleTracker(FleetEntity[VehicleCoordinator], TrackerEntity):
    """Position of a vehicle."""

    _attr_source_type = SourceType.GPS

    @property
    def available(self) -> bool:
        """Return whether the position is known and not withheld."""
        vehicle = self.coordinator.data.get(self._uid)
        return super().available and vehicle is not None and not vehicle.hidden

    @property
    def latitude(self) -> float | None:
        """Return the latitude."""
        vehicle = self.coordinator.data.get(self._uid)
        return vehicle.latitude if vehicle else None

    @property
    def longitude(self) -> float | None:
        """Return the longitude."""
        vehicle = self.coordinator.data.get(self._uid)
        return vehicle.longitude if vehicle else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return details about the position."""
        if (vehicle := self.coordinator.data.get(self._uid)) is None:
            return None
        return {
            "object_number": vehicle.number,
            "course": vehicle.course,
            "gps_status": vehicle.gps_status,
        }
