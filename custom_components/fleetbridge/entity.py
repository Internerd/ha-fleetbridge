"""Base entity and helpers shared by all platforms."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity, EntityDescription
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
)

from .const import DOMAIN
from .coordinator import FleetConfigEntry
from .models import Vehicle


class FleetEntity[CoordinatorT: DataUpdateCoordinator](CoordinatorEntity[CoordinatorT]):
    """An entity that belongs to one vehicle."""

    _attr_has_entity_name = True
    _attr_attribution = "Data provided by WEBFLEET.connect"

    def __init__(
        self,
        coordinator: CoordinatorT,
        vehicle: Vehicle,
        description: EntityDescription,
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self.entity_description = description
        self._uid = vehicle.uid
        self._attr_unique_id = f"{vehicle.uid}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, vehicle.uid)},
            name=vehicle.name,
            model=vehicle.object_type,
        )


@callback
def async_track_vehicles(
    entry: FleetConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    create: Callable[[Vehicle], Iterable[Entity]],
) -> None:
    """Add entities for current vehicles and for those that show up later.

    `create` may also return more entities for a known vehicle over time, e.g.
    the fuel level once it is reported for the first time.
    """
    coordinator = entry.runtime_data.vehicles
    known: set[str] = set()

    @callback
    def _async_check() -> None:
        new: list[Entity] = []
        for vehicle in coordinator.data.values():
            for entity in create(vehicle):
                if entity.unique_id and entity.unique_id not in known:
                    known.add(entity.unique_id)
                    new.append(entity)
        if new:
            async_add_entities(new)

    entry.async_on_unload(coordinator.async_add_listener(_async_check))
    _async_check()
