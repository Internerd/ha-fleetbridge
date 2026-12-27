"""Near real-time updates through a server-side message queue (experimental)."""

from __future__ import annotations

import asyncio
import logging
import time

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .api import (
    FleetApiError,
    FleetAuthError,
    FleetClient,
    FleetQueueMissingError,
    FleetQuotaError,
)
from .const import CONF_QUEUE_CREATED, OPT_QUEUE_INTERVAL
from .coordinator import FleetConfigEntry, VehicleCoordinator, get_options

_LOGGER = logging.getLogger(__name__)

# A full batch means more messages are waiting; 7 s stays below 10 pops/min.
BATCH_SIZE = 500
DRAIN_INTERVAL = 7
MAX_BACKOFF = 300
# createQueueExtern is limited to 10 requests per 24 hours.
CREATE_INTERVAL = 3 * 3600


class QueueWorker:
    """Fetches, applies and acknowledges messages, strictly one after another."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: FleetConfigEntry,
        client: FleetClient,
        coordinator: VehicleCoordinator,
    ) -> None:
        """Initialize the worker."""
        self._hass = hass
        self._entry = entry
        self._client = client
        self._coordinator = coordinator
        self._interval = int(get_options(entry)[OPT_QUEUE_INTERVAL])
        self._last_create: float | None = None
        self.failures = 0
        self.last_error: str | None = None

    async def async_run(self) -> None:
        """Process messages until the task is cancelled."""
        while True:
            try:
                delay: float = await self._async_cycle()
            except FleetAuthError as err:
                _LOGGER.warning("Message queue stopped: %s", err)
                self.last_error = str(err)
                self._entry.async_start_reauth(self._hass)
                return
            except FleetApiError as err:
                delay = self._failed(err)
            else:
                if self.failures:
                    _LOGGER.info("Message queue is working again")
                self.failures = 0
                self.last_error = None
            await asyncio.sleep(delay)

    def _failed(self, err: FleetApiError) -> float:
        """Log only the first failure in a row and return the backoff."""
        log = _LOGGER.debug if self.failures else _LOGGER.warning
        log("Message queue unavailable, polling continues: %s", err)
        self.failures += 1
        self.last_error = str(err)
        delay = min(self._interval * 2 ** min(self.failures, 10), MAX_BACKOFF)
        if isinstance(err, FleetQuotaError):
            delay = max(delay, err.retry_after)
        return delay

    async def _async_cycle(self) -> float:
        """Run one pop/apply/ack cycle and return the time until the next."""
        try:
            messages = await self._client.async_pop_messages()
        except FleetQueueMissingError:
            await self._async_create()
            return self._interval
        if not messages:
            return self._interval
        self._coordinator.async_apply_messages(messages)
        await self._client.async_ack_messages()
        return DRAIN_INTERVAL if len(messages) >= BATCH_SIZE else self._interval

    async def _async_create(self) -> None:
        now = time.monotonic()
        if self._last_create is not None:
            wait = self._last_create + CREATE_INTERVAL - now
            if wait > 0:
                raise FleetQuotaError(
                    "The message queue is missing although it was just created",
                    wait,
                    None,
                )
        self._last_create = now
        if await self._client.async_create_queue():
            _LOGGER.debug("Created the message queue")
            self._hass.config_entries.async_update_entry(
                self._entry, data={**self._entry.data, CONF_QUEUE_CREATED: True}
            )


async def async_delete_own_queue(client: FleetClient, entry: ConfigEntry) -> bool:
    """Delete the queue if this entry created it; return False on failure."""
    if not entry.data.get(CONF_QUEUE_CREATED):
        return True
    try:
        await client.async_delete_queue()
    except FleetApiError as err:
        _LOGGER.warning(
            "Could not delete the message queue, the service removes it after "
            "30 days without use: %s",
            err,
        )
        return False
    return True
