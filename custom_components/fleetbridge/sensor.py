"""Sensors per vehicle."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfLength,
    UnitOfSpeed,
    UnitOfVolume,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import OPT_DRIVERS
from .coordinator import (
    FleetConfigEntry,
    TripCoordinator,
    VehicleCoordinator,
    get_options,
)
from .entity import FleetEntity, async_track_vehicles
from .models import WORK_STATES, TripSummary, Vehicle

PARALLEL_UPDATES = 0

# Home Assistant rejects states longer than this.
MAX_STATE_LENGTH = 255


@dataclass(frozen=True, kw_only=True)
class VehicleSensorDescription(SensorEntityDescription):
    """Describes a sensor fed by the object report."""

    value_fn: Callable[[Vehicle], str | float | datetime | None]
    # Unavailable while a private trip is hidden.
    private: bool = False
    # Only created once the vehicle has reported a value.
    optional: bool = False
    attributes_fn: Callable[[Vehicle], dict[str, Any]] | None = None


@dataclass(frozen=True, kw_only=True)
class TripSensorDescription(SensorEntityDescription):
    """Describes a sensor fed by the trip report."""

    value_fn: Callable[[TripSummary], float]


def _coordinates(
    latitude: float | None, longitude: float | None
) -> dict[str, str | None]:
    """Return coordinates as text that can be pasted into any map.

    Attributes called latitude and longitude would put the sensor on Home
    Assistant's map, on top of the vehicle's device tracker.
    """
    if latitude is None or longitude is None:
        return {"coordinates": None}
    return {"coordinates": f"{latitude:.6f}, {longitude:.6f}"}


SENSORS = (
    VehicleSensorDescription(
        key="odometer",
        translation_key="odometer",
        device_class=SensorDeviceClass.DISTANCE,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        suggested_display_precision=0,
        value_fn=lambda vehicle: vehicle.odometer,
    ),
    VehicleSensorDescription(
        key="fuel_level",
        translation_key="fuel_level",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        suggested_display_precision=0,
        optional=True,
        value_fn=lambda vehicle: vehicle.fuel_level,
    ),
    VehicleSensorDescription(
        key="fuel_volume",
        translation_key="fuel_volume",
        device_class=SensorDeviceClass.VOLUME_STORAGE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfVolume.LITERS,
        suggested_display_precision=1,
        optional=True,
        value_fn=lambda vehicle: vehicle.fuel_volume,
    ),
    VehicleSensorDescription(
        key="speed",
        translation_key="speed",
        device_class=SensorDeviceClass.SPEED,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfSpeed.KILOMETERS_PER_HOUR,
        private=True,
        value_fn=lambda vehicle: vehicle.speed,
    ),
    VehicleSensorDescription(
        key="address",
        translation_key="address",
        private=True,
        value_fn=lambda vehicle: vehicle.address,
        attributes_fn=lambda vehicle: _coordinates(vehicle.latitude, vehicle.longitude),
    ),
    VehicleSensorDescription(
        key="last_position",
        translation_key="last_position",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda vehicle: vehicle.position_time,
    ),
    VehicleSensorDescription(
        key="last_message",
        translation_key="last_message",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda vehicle: vehicle.message_time,
    ),
    VehicleSensorDescription(
        key="destination",
        translation_key="destination",
        private=True,
        value_fn=lambda vehicle: vehicle.destination,
        attributes_fn=lambda vehicle: _coordinates(
            vehicle.destination_latitude, vehicle.destination_longitude
        ),
    ),
    VehicleSensorDescription(
        key="destination_eta",
        translation_key="destination_eta",
        device_class=SensorDeviceClass.TIMESTAMP,
        private=True,
        value_fn=lambda vehicle: vehicle.destination_eta,
    ),
    VehicleSensorDescription(
        key="destination_distance",
        translation_key="destination_distance",
        device_class=SensorDeviceClass.DISTANCE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfLength.METERS,
        suggested_unit_of_measurement=UnitOfLength.KILOMETERS,
        suggested_display_precision=1,
        private=True,
        value_fn=lambda vehicle: vehicle.destination_distance,
    ),
)

DRIVER_SENSORS = (
    VehicleSensorDescription(
        key="driver",
        translation_key="driver",
        value_fn=lambda vehicle: vehicle.driver_name or vehicle.driver_number,
    ),
    VehicleSensorDescription(
        key="driver_state",
        translation_key="driver_state",
        device_class=SensorDeviceClass.ENUM,
        options=list(WORK_STATES.values()),
        value_fn=lambda vehicle: vehicle.driver_state,
    ),
)

TRIP_SENSORS = (
    TripSensorDescription(
        key="trips_today",
        translation_key="trips_today",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda trips: trips.count,
    ),
    TripSensorDescription(
        key="distance_today",
        translation_key="distance_today",
        device_class=SensorDeviceClass.DISTANCE,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        suggested_display_precision=1,
        value_fn=lambda trips: round(trips.distance, 3),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FleetConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the sensors."""
    data = entry.runtime_data
    descriptions = SENSORS
    if get_options(entry)[OPT_DRIVERS]:
        descriptions += DRIVER_SENSORS

    def _create(vehicle: Vehicle) -> Iterator[SensorEntity]:
        for description in descriptions:
            if not description.optional or description.value_fn(vehicle) is not None:
                yield VehicleSensor(data.vehicles, vehicle, description)
        if data.trips:
            for trip_description in TRIP_SENSORS:
                yield TripSensor(data.trips, vehicle, trip_description)

    async_track_vehicles(entry, async_add_entities, _create)


class VehicleSensor(FleetEntity[VehicleCoordinator], SensorEntity):
    """A sensor fed by the object report."""

    entity_description: VehicleSensorDescription

    @property
    def available(self) -> bool:
        """Return whether the vehicle is known and the value is not withheld."""
        vehicle = self.coordinator.data.get(self._uid)
        return (
            super().available
            and vehicle is not None
            and not (self.entity_description.private and vehicle.hidden)
        )

    @property
    def native_value(self) -> str | float | datetime | None:
        """Return the current value."""
        if (vehicle := self.coordinator.data.get(self._uid)) is None:
            return None
        value = self.entity_description.value_fn(vehicle)
        return value[:MAX_STATE_LENGTH] if isinstance(value, str) else value

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return additional details."""
        vehicle = self.coordinator.data.get(self._uid)
        if vehicle is None or self.entity_description.attributes_fn is None:
            return None
        return self.entity_description.attributes_fn(vehicle)


class TripSensor(FleetEntity[TripCoordinator], SensorEntity):
    """A sensor fed by the trip report."""

    entity_description: TripSensorDescription

    @property
    def available(self) -> bool:
        """Return whether a trip report has been received."""
        return super().available and self.coordinator.data is not None

    @property
    def native_value(self) -> float | None:
        """Return today's total; no trips at all means zero."""
        if self.coordinator.data is None:
            return None
        trips = self.coordinator.data.get(self._uid, TripSummary())
        return self.entity_description.value_fn(trips)
