"""FleetBridge: vehicle data from WEBFLEET.connect in Home Assistant."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceEntry
from homeassistant.util.hass_dict import HassKey

from .api import AccountState, FleetClient
from .const import (
    CONF_ACCOUNT,
    CONF_API_KEY,
    CONF_QUEUE_CREATED,
    DOMAIN,
    OPT_DRIVERS,
    OPT_QUEUE,
    OPT_TRIPS,
)
from .coordinator import (
    FleetConfigEntry,
    FleetData,
    TripCoordinator,
    VehicleCoordinator,
    get_options,
)
from .message_queue import QueueWorker, async_delete_own_queue

PLATFORMS = [Platform.BINARY_SENSOR, Platform.DEVICE_TRACKER, Platform.SENSOR]

DATA_ACCOUNTS: HassKey[dict[tuple[str, str], AccountState]] = HassKey(DOMAIN)

DRIVER_KEYS = ("driver", "driver_state")
TRIP_KEYS = ("trips_today", "distance_today")


def create_client(hass: HomeAssistant, data: Mapping[str, Any]) -> FleetClient:
    """Create a client that shares lock and quotas with others of its user."""
    account, username = data[CONF_ACCOUNT], data[CONF_USERNAME]
    state = hass.data.setdefault(DATA_ACCOUNTS, {}).setdefault(
        (account.casefold(), username.casefold()), AccountState()
    )
    return FleetClient(
        async_get_clientsession(hass),
        state,
        account=account,
        username=username,
        password=data[CONF_PASSWORD],
        apikey=data[CONF_API_KEY],
        lang="de" if hass.config.language.startswith("de") else "en",
    )


async def async_setup_entry(hass: HomeAssistant, entry: FleetConfigEntry) -> bool:
    """Set up FleetBridge from a config entry."""
    options = get_options(entry)
    client = create_client(hass, entry.data)

    vehicles = VehicleCoordinator(hass, entry, client)
    await vehicles.async_config_entry_first_refresh()

    trips = TripCoordinator(hass, entry, client) if options[OPT_TRIPS] else None
    queue = QueueWorker(hass, entry, client, vehicles) if options[OPT_QUEUE] else None
    entry.runtime_data = FleetData(client, vehicles, trips, queue)

    _remove_disabled_entities(hass, entry, options)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    if trips:
        # In the background: the trip report is optional and may be slow.
        entry.async_create_background_task(
            hass, trips.async_refresh(), f"{DOMAIN} first trip report"
        )
    if queue:
        entry.async_create_background_task(
            hass, queue.async_run(), f"{DOMAIN} message queue"
        )
    elif entry.data.get(CONF_QUEUE_CREATED):
        entry.async_create_background_task(
            hass, _async_drop_queue(hass, entry, client), f"{DOMAIN} delete queue"
        )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: FleetConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete the message queue together with the entry."""
    await async_delete_own_queue(create_client(hass, entry.data), entry)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: FleetConfigEntry, device: DeviceEntry
) -> bool:
    """Allow deleting devices of vehicles that are no longer in the account."""
    vehicles = entry.runtime_data.vehicles.data
    return not any(
        domain == DOMAIN and uid in vehicles for domain, uid in device.identifiers
    )


async def _async_drop_queue(
    hass: HomeAssistant, entry: ConfigEntry, client: FleetClient
) -> None:
    """Delete the queue after queue mode was switched off."""
    if await async_delete_own_queue(client, entry):
        data = {k: v for k, v in entry.data.items() if k != CONF_QUEUE_CREATED}
        hass.config_entries.async_update_entry(entry, data=data)


def _remove_disabled_entities(
    hass: HomeAssistant, entry: ConfigEntry, options: Mapping[str, Any]
) -> None:
    """Remove entities whose option was switched off, instead of orphaning them."""
    suffixes = tuple(
        f"_{key}"
        for option, keys in ((OPT_DRIVERS, DRIVER_KEYS), (OPT_TRIPS, TRIP_KEYS))
        if not options[option]
        for key in keys
    )
    if not suffixes:
        return
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.unique_id.endswith(suffixes):
            registry.async_remove(entity.entity_id)
