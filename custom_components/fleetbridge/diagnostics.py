"""Diagnostics with everything identifying redacted."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from .const import CONF_ACCOUNT, CONF_API_KEY
from .coordinator import FleetConfigEntry, get_options

TO_REDACT = {
    CONF_ACCOUNT,
    CONF_API_KEY,
    CONF_PASSWORD,
    CONF_USERNAME,
    "address",
    "destination",
    "destination_latitude",
    "destination_longitude",
    "driver_name",
    "driver_number",
    "latitude",
    "longitude",
    "name",
    "number",
    "uid",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: FleetConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    data = entry.runtime_data
    state = data.client.state
    return {
        # Not the whole entry: its title and unique id are the account name.
        "data": async_redact_data(dict(entry.data), TO_REDACT),
        "options": get_options(entry),
        "vehicles": [
            async_redact_data(asdict(vehicle), TO_REDACT)
            for vehicle in data.vehicles.data.values()
        ],
        "vehicles_last_update_success": data.vehicles.last_update_success,
        "trips": (
            [asdict(trips) for trips in (data.trips.data or {}).values()]
            if data.trips
            else None
        ),
        "queue": (
            {"failures": data.queue.failures, "last_error": data.queue.last_error}
            if data.queue
            else None
        ),
        "paused_actions": {
            action: round(remaining)
            for action in state.blocked_until
            if (remaining := state.remaining(action))
        },
    }
