"""Tests for unit conversion, privacy and message merging."""

from datetime import UTC, datetime

import pytest

from custom_components.fleetbridge.models import (
    TripSummary,
    Vehicle,
    merge_message,
    summarize_trips,
)

from .conftest import vehicle


def parse(record, hide_private=True, drivers=True) -> Vehicle:
    """Parse a record."""
    return Vehicle.from_record(record, hide_private=hide_private, drivers=drivers)


def test_units() -> None:
    """Raw values are converted."""
    car = parse(vehicle(fuellevel_milliliters="42500"))
    assert (car.latitude, car.longitude) == (51.339695, 12.373074)
    assert car.odometer == 123456.7
    assert car.fuel_level == 75.5
    assert car.fuel_volume == 42.5
    assert car.speed == 48
    assert car.destination_distance == 12500
    assert car.position_time == datetime(2026, 12, 27, 10, tzinfo=UTC)
    assert car.gps_status == "ok"
    assert car.driver_state == "working"
    assert car.ignition is True
    assert car.standstill is False


def test_missing_fields() -> None:
    """The interface omits empty fields."""
    car = parse({"objectuid": "x"})
    assert car.name == "x"
    assert car.latitude is None
    assert car.ignition is None
    assert car.private_trip is None


def test_garbage() -> None:
    """Unexpected values do not raise."""
    car = parse(vehicle(speed="", odometer="abc", pos_time="never", status=0))
    assert (car.speed, car.odometer, car.position_time) == (None, None, None)
    assert car.gps_status == "invalid"
    zero = parse(vehicle(latitude_mdeg=0, longitude_mdeg=0))
    assert zero.latitude is None


def test_private_trip() -> None:
    """Location data is dropped at the source."""
    car = parse(vehicle(tripmode=1))
    assert car.hidden
    for name in ("latitude", "longitude", "address", "speed", "course"):
        assert getattr(car, name) is None
    assert car.destination is None
    assert car.destination_latitude is None
    assert car.odometer == 123456.7
    shown = parse(vehicle(tripmode=1), hide_private=False)
    assert not shown.hidden
    assert shown.private_trip
    assert shown.address


def test_drivers_off() -> None:
    """Driver data is ignored unless enabled."""
    car = parse(vehicle(), drivers=False)
    assert (car.driver_name, car.driver_number, car.driver_state) == (None,) * 3


def test_trips() -> None:
    """Trips are summed up, odometer corrections are not trips."""
    assert summarize_trips(
        [
            {"objectuid": "a", "tripmode": 2, "distance": 1500},
            {"objectuid": "a", "tripmode": 1, "distance": "2500"},
            {"objectuid": "a", "tripmode": 4, "distance": 999999},
            {"objectuid": "b", "tripmode": 2},
        ]
    ) == {"a": TripSummary(2, 4.0), "b": TripSummary(1, 0.0)}


MESSAGE = {
    "msg_time": "2026-12-27T10:01:00Z",
    "pos_time": "2026-12-27T10:01:00Z",
    "pos_latitude": 51000000,
    "pos_longitude": 12000000,
    "pos_text": "Neu",
    "speed": 60,
    "ign": 1,
    "odometer": 1234580,
}


def test_merge_newer() -> None:
    """A newer message replaces position and state."""
    merged = merge_message(vehicle(standstill=1), MESSAGE)
    car = parse(merged)
    assert (car.latitude, car.address, car.speed) == (51.0, "Neu", 60)
    assert car.odometer == 123458.0
    assert car.standstill is False
    assert car.message_time == datetime(2026, 12, 27, 10, 1, tzinfo=UTC)
    # Repeated because an ack got lost.
    assert merge_message(merged, MESSAGE) is None


@pytest.mark.parametrize(
    "changes",
    [
        {"msg_time": "2026-12-27T09:00:00Z", "pos_time": "2026-12-27T09:00:00Z"},
        {"msg_time": None},
        {"msg_time": "garbage"},
    ],
)
def test_merge_stale(changes) -> None:
    """Old or undated messages change nothing."""
    assert merge_message(vehicle(), {**MESSAGE, **changes}) is None


def test_merge_without_position() -> None:
    """Text messages carry no state and must not move the clock."""
    text = {"msg_time": "2026-12-27T10:05:00Z", "msg_text": "Hallo"}
    assert merge_message(vehicle(), text) is None
    merged = merge_message(vehicle(), {**text, "ign": 0})
    assert merged["ignition"] == 0
    assert merged["latitude_mdeg"] == 51339695


def test_merge_drops_old_address() -> None:
    """The old address must not stick to new coordinates."""
    message = {k: v for k, v in MESSAGE.items() if k != "pos_text"}
    assert parse(merge_message(vehicle(), message)).address is None


def test_merge_private() -> None:
    """A private trip announced by the queue hides the position at once."""
    merged = merge_message(vehicle(), {**MESSAGE, "trip_mode": 1})
    assert parse(merged).latitude is None
