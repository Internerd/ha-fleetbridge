"""Vehicle data as delivered by the object report and the message queue."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from homeassistant.util import dt as dt_util

TRIP_MODE_PRIVATE = 1
TRIP_MODE_CORRECTION = 4

BASE_COLUMNS = [
    "objectuid",
    "objectno",
    "objectname",
    "objecttype",
    "deleted",
    "msgtime",
    "latitude_mdeg",
    "longitude_mdeg",
    "postext",
    "pos_time",
    "speed",
    "course",
    "status",
    "odometer",
    "fuellevel",
    "fuellevel_milliliters",
    "ignition",
    "standstill",
    "tripmode",
    "dest_text",
    "dest_latitude",
    "dest_longitude",
    "dest_eta",
    "dest_distance",
]
DRIVER_COLUMNS = ["driver", "drivername", "driver_currentworkstate"]
TRIP_COLUMNS = ["tripid", "tripmode", "objectuid", "distance"]

GPS_STATUS = {"A": "ok", "V": "inaccurate", "L": "last_known", "0": "invalid"}
WORK_STATES = {
    0: "unknown_state",
    1: "free_time",
    2: "pause",
    3: "standby",
    4: "working",
    5: "driving",
    6: "other_work",
}

# Queue message field -> object report field.
_QUEUE_STATE_FIELDS = {
    "ign": "ignition",
    "odometer": "odometer",
    "trip_mode": "tripmode",
}
_QUEUE_POSITION_FIELDS = {
    "pos_latitude": "latitude_mdeg",
    "pos_longitude": "longitude_mdeg",
    "pos_text": "postext",
    "speed": "speed",
    "course": "course",
    "status": "status",
}


def _int(value: Any) -> int | None:
    """Parse a number; the interface sends many of them as strings."""
    try:
        return int(float(value))
    except (TypeError, ValueError, OverflowError):
        return None


def _bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    number = _int(value)
    return None if number is None else number != 0


def _text(value: Any) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text or None


def _time(value: Any) -> datetime | None:
    """Parse a timestamp; without an offset it is UTC."""
    if not isinstance(value, str) or not (parsed := dt_util.parse_datetime(value)):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return dt_util.as_utc(parsed)


def _scaled(value: Any, divisor: int) -> float | None:
    number = _int(value)
    return None if number is None else number / divisor


def _coordinates(latitude: Any, longitude: Any) -> tuple[float | None, float | None]:
    """Convert microdegrees; 0/0 means that there is no position."""
    lat, lon = _scaled(latitude, 1_000_000), _scaled(longitude, 1_000_000)
    if lat is None or lon is None or not (lat or lon):
        return None, None
    return lat, lon


@dataclass(frozen=True, slots=True, kw_only=True)
class Vehicle:
    """Current state of one vehicle, in the units Home Assistant shows."""

    uid: str
    name: str
    number: str | None
    object_type: str | None
    message_time: datetime | None
    position_time: datetime | None
    gps_status: str | None
    odometer: float | None
    fuel_level: float | None
    fuel_volume: float | None
    ignition: bool | None
    standstill: bool | None
    private_trip: bool | None
    driver_number: str | None
    driver_name: str | None
    driver_state: str | None

    # Withheld during private trips.
    hidden: bool
    latitude: float | None
    longitude: float | None
    address: str | None
    speed: int | None
    course: int | None
    destination: str | None
    destination_latitude: float | None
    destination_longitude: float | None
    destination_eta: datetime | None
    destination_distance: int | None

    @classmethod
    def from_record(
        cls, record: Mapping[str, Any], *, hide_private: bool, drivers: bool
    ) -> Vehicle:
        """Build a vehicle from an object report record."""
        private = _int(record.get("tripmode")) == TRIP_MODE_PRIVATE
        hidden = private and hide_private
        # Dropped here rather than in the entities, so that neither attributes
        # nor diagnostics can leak them.
        place: Mapping[str, Any] = {} if hidden else record
        person: Mapping[str, Any] = record if drivers else {}

        latitude, longitude = _coordinates(
            place.get("latitude_mdeg"), place.get("longitude_mdeg")
        )
        destination_latitude, destination_longitude = _coordinates(
            place.get("dest_latitude"), place.get("dest_longitude")
        )

        uid = str(record["objectuid"])
        number = _text(record.get("objectno"))
        work_state = _int(person.get("driver_currentworkstate"))
        return cls(
            uid=uid,
            name=_text(record.get("objectname")) or number or uid,
            number=number,
            object_type=_text(record.get("objecttype")),
            message_time=_time(record.get("msgtime")),
            position_time=_time(record.get("pos_time")),
            gps_status=GPS_STATUS.get(str(record.get("status"))),
            odometer=_scaled(record.get("odometer"), 10),
            fuel_level=_scaled(record.get("fuellevel"), 10),
            fuel_volume=_scaled(record.get("fuellevel_milliliters"), 1000),
            ignition=_bool(record.get("ignition")),
            standstill=_bool(record.get("standstill")),
            private_trip=None if record.get("tripmode") is None else private,
            driver_number=_text(person.get("driver")),
            driver_name=_text(person.get("drivername")),
            driver_state=None if work_state is None else WORK_STATES.get(work_state),
            hidden=hidden,
            latitude=latitude,
            longitude=longitude,
            address=_text(place.get("postext")),
            speed=_int(place.get("speed")),
            course=_int(place.get("course")),
            destination=_text(place.get("dest_text")),
            destination_latitude=destination_latitude,
            destination_longitude=destination_longitude,
            destination_eta=_time(place.get("dest_eta")),
            destination_distance=_int(place.get("dest_distance")),
        )


@dataclass(frozen=True, slots=True)
class TripSummary:
    """Trips of one vehicle that ended today."""

    count: int = 0
    distance: float = 0.0


def summarize_trips(records: list[dict[str, Any]]) -> dict[str, TripSummary]:
    """Add up trips per vehicle, ignoring manual odometer corrections."""
    totals: dict[str, TripSummary] = {}
    for record in records:
        uid = record.get("objectuid")
        if uid is None or _int(record.get("tripmode")) == TRIP_MODE_CORRECTION:
            continue
        previous = totals.get(str(uid), TripSummary())
        totals[str(uid)] = TripSummary(
            previous.count + 1,
            previous.distance + (_int(record.get("distance")) or 0) / 1000,
        )
    return totals


def merge_message(
    record: Mapping[str, Any], message: Mapping[str, Any]
) -> dict[str, Any] | None:
    """Apply a queue message to an object report record.

    Returns None if the message carries nothing new. Messages may arrive out
    of order and are repeated until acknowledged, and the object report may
    already be ahead of them, so only the timestamps decide.
    """
    message_time = _time(message.get("msg_time"))
    if message_time is None:
        return None
    merged = dict(record)
    changed = False

    known = _time(record.get("msgtime"))
    if known is None or message_time > known:
        for source, target in _QUEUE_STATE_FIELDS.items():
            if message.get(source) is not None:
                merged[target] = message[source]
                changed = True

    position_time = _time(message.get("pos_time")) or message_time
    known = _time(record.get("pos_time"))
    if (
        message.get("pos_latitude") is not None
        and message.get("pos_longitude") is not None
        and (known is None or position_time > known)
    ):
        # A field missing here is empty, not unchanged: keeping the old address
        # would attach it to the new coordinates.
        for source, target in _QUEUE_POSITION_FIELDS.items():
            merged[target] = message.get(source)
        merged["pos_time"] = position_time.isoformat()
        # Messages have no standstill flag; a moving vehicle is unambiguous.
        if _int(message.get("speed")):
            merged["standstill"] = 0
        changed = True

    if not changed:
        return None
    known = _time(record.get("msgtime"))
    if known is None or message_time > known:
        merged["msgtime"] = message_time.isoformat()
    return merged
