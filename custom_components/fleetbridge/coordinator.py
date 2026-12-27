"""Coordinators that poll the object report and the trip report."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import FleetApiError, FleetAuthError, FleetClient
from .const import (
    DEFAULT_OPTIONS,
    DOMAIN,
    OPT_DRIVERS,
    OPT_HIDE_PRIVATE,
    OPT_SCAN_INTERVAL,
    TRIP_INTERVAL,
    TRIP_RETRY_INTERVAL,
)
from .models import (
    BASE_COLUMNS,
    DRIVER_COLUMNS,
    TRIP_COLUMNS,
    TripSummary,
    Vehicle,
    merge_message,
    summarize_trips,
)

if TYPE_CHECKING:
    from .message_queue import QueueWorker

_LOGGER = logging.getLogger(__name__)


@dataclass
class FleetData:
    """Runtime data of a config entry."""

    client: FleetClient
    vehicles: VehicleCoordinator
    trips: TripCoordinator | None
    queue: QueueWorker | None


type FleetConfigEntry = ConfigEntry[FleetData]


def get_options(entry: ConfigEntry) -> dict[str, Any]:
    """Return the entry's options with defaults filled in."""
    return {**DEFAULT_OPTIONS, **entry.options}


class VehicleCoordinator(DataUpdateCoordinator[dict[str, Vehicle]]):
    """Polls the state of all vehicles with a single request."""

    config_entry: FleetConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: FleetConfigEntry, client: FleetClient
    ) -> None:
        """Initialize the coordinator."""
        options = get_options(entry)
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} vehicles",
            update_interval=_seconds(options[OPT_SCAN_INTERVAL]),
            always_update=False,
        )
        self._client = client
        self._drivers: bool = options[OPT_DRIVERS]
        self._hide_private: bool = options[OPT_HIDE_PRIVATE]
        # Driver data is not even requested unless it is wanted.
        self._columns = BASE_COLUMNS + (DRIVER_COLUMNS if self._drivers else [])
        self._records: dict[str, dict[str, Any]] = {}

    async def _async_update_data(self) -> dict[str, Vehicle]:
        try:
            records = await self._client.async_get_objects(self._columns)
        except FleetAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except FleetApiError as err:
            raise UpdateFailed(str(err)) from err
        self._records = {
            str(record["objectuid"]): record
            for record in records
            if record.get("objectuid") and record.get("deleted") not in (True, "true")
        }
        return self._build()

    def _build(self) -> dict[str, Vehicle]:
        return {
            uid: Vehicle.from_record(
                record, hide_private=self._hide_private, drivers=self._drivers
            )
            for uid, record in self._records.items()
        }

    @callback
    def async_apply_messages(self, messages: list[dict[str, Any]]) -> None:
        """Merge queue messages into the polled state."""
        by_number = {
            str(record["objectno"]): uid
            for uid, record in self._records.items()
            if record.get("objectno") is not None
        }
        changed = False
        for message in messages:
            uid = str(message.get("objectuid") or "")
            if uid not in self._records:
                uid = by_number.get(str(message.get("objectno")), "")
            if uid not in self._records:
                continue
            if merged := merge_message(self._records[uid], message):
                self._records[uid] = merged
                changed = True
        if changed:
            # Not async_set_updated_data(): it restarts the polling interval,
            # so a busy queue would postpone polling forever.
            self.data = self._build()
            self.async_update_listeners()


class TripCoordinator(DataUpdateCoordinator[dict[str, TripSummary]]):
    """Polls today's trips."""

    config_entry: FleetConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: FleetConfigEntry, client: FleetClient
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} trips",
            update_interval=TRIP_INTERVAL,
            always_update=False,
        )
        self._client = client

    async def _async_update_data(self) -> dict[str, TripSummary]:
        # Short retry after a failure, e.g. when a reload hit the quota of one
        # request per minute.
        self.update_interval = TRIP_RETRY_INTERVAL
        try:
            records = await self._client.async_get_trips_today(TRIP_COLUMNS)
        except FleetAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except FleetApiError as err:
            raise UpdateFailed(str(err)) from err
        self.update_interval = TRIP_INTERVAL
        return summarize_trips(records)


def _seconds(value: float) -> timedelta:
    return timedelta(seconds=int(value))
