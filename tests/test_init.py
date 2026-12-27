"""Tests for setup, entities, polling, queue and diagnostics."""

import asyncio
from datetime import timedelta
import json
import logging

from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.fleetbridge import (
    api,
    async_remove_config_entry_device,
    message_queue,
)
from custom_components.fleetbridge.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .conftest import CREDENTIALS, vehicle


async def setup(hass, entry) -> None:
    """Set up an entry including its background tasks."""
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=not entry.options)


async def tick(hass, seconds: float) -> None:
    """Advance time."""
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=seconds))
    await hass.async_block_till_done()


async def test_entities(hass, server, make_entry) -> None:
    """A vehicle becomes a device with the expected entities."""
    server.responses[api.ACTION_TRIPS] = [
        {"objectuid": "1-100-A", "tripmode": 2, "distance": 12345}
    ]
    entry = make_entry()
    await setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED

    tracker = hass.states.get("device_tracker.transporter")
    assert tracker.attributes["latitude"] == 51.339695
    assert tracker.attributes["source_type"] == "gps"
    expected = {
        "sensor.transporter_odometer": "123456.7",
        "sensor.transporter_fuel_level": "75.5",
        "sensor.transporter_speed": "48",
        "sensor.transporter_address": "Inselstraße 22, 04103 Leipzig",
        "sensor.transporter_last_position": "2026-12-27T10:00:00+00:00",
        "sensor.transporter_destination": "Kunde",
        "sensor.transporter_estimated_arrival": "2026-12-27T11:00:00+00:00",
        "sensor.transporter_distance_to_destination": "12.5",
        "sensor.transporter_trips_today": "1",
        "sensor.transporter_distance_today": "12.345",
        "binary_sensor.transporter_ignition": "on",
        "binary_sensor.transporter_standstill": "off",
        "binary_sensor.transporter_gps_valid": "on",
        "binary_sensor.transporter_private_trip": "off",
    }
    assert {key: hass.states.get(key).state for key in expected} == expected

    address = hass.states.get("sensor.transporter_address").attributes
    assert address["coordinates"] == "51.339695, 12.373074"
    assert "latitude" not in address
    destination = hass.states.get("sensor.transporter_destination").attributes
    assert destination["coordinates"] == "51.500000, 12.500000"

    # Not reported, so not created.
    assert hass.states.get("sensor.transporter_fuel_volume") is None
    # Driver data is off by default and not even requested.
    assert hass.states.get("sensor.transporter_driver") is None
    assert "driver" not in server.calls[0][1]["columnfilter"]

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_driver_option(hass, server, make_entry) -> None:
    """Driver entities appear and disappear with the option."""
    entry = make_entry({"drivers": True, "trip_report": False})
    await setup(hass, entry)
    assert hass.states.get("sensor.transporter_driver").state == "Erika Muster"
    assert hass.states.get("sensor.transporter_driver_work_state").state == "working"
    assert "drivername" in server.calls[0][1]["columnfilter"]
    assert server.count(api.ACTION_TRIPS) == 0

    hass.config_entries.async_update_entry(entry, options={"drivers": False})
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    assert registry.async_get("sensor.transporter_driver") is None
    assert registry.async_get("sensor.transporter_driver_work_state") is None


async def test_private_trip(hass, server, make_entry) -> None:
    """Position entities are unavailable during a private trip."""
    server.responses[api.ACTION_OBJECTS] = [vehicle(tripmode=1)]
    await setup(hass, make_entry())
    for entity_id in (
        "device_tracker.transporter",
        "sensor.transporter_address",
        "sensor.transporter_speed",
        "sensor.transporter_destination",
    ):
        state = hass.states.get(entity_id)
        assert state.state == "unavailable"
        assert not {"coordinates", "latitude", "course"} & set(state.attributes)
    assert hass.states.get("binary_sensor.transporter_private_trip").state == "on"
    assert hass.states.get("sensor.transporter_odometer").state == "123456.7"


async def test_new_and_removed_vehicles(hass, server, make_entry) -> None:
    """Vehicles come and go without a restart."""
    entry = make_entry()
    await setup(hass, entry)
    server.responses[api.ACTION_OBJECTS] = [
        vehicle("2", objectno="002", objectname="Kombi"),
        vehicle("3", objectname="Alt", deleted=True),
    ]
    await tick(hass, 61)
    assert hass.states.get("device_tracker.kombi") is not None
    assert hass.states.get("device_tracker.alt") is None
    assert hass.states.get("device_tracker.transporter").state == "unavailable"

    removable = {
        device.name: await async_remove_config_entry_device(hass, entry, device)
        for device in dr.async_entries_for_config_entry(
            dr.async_get(hass), entry.entry_id
        )
    }
    assert removable == {"Transporter": True, "Kombi": False}


async def test_poll_failure_recovers(hass, server, make_entry) -> None:
    """One failed poll makes entities unavailable until the next success."""
    await setup(hass, make_entry())
    server.queued[api.ACTION_OBJECTS] = [TimeoutError()]
    await tick(hass, 61)
    assert hass.states.get("sensor.transporter_odometer").state == "unavailable"
    await tick(hass, 122)
    assert hass.states.get("sensor.transporter_odometer").state == "123456.7"


async def test_trip_failure_is_isolated(hass, server, make_entry) -> None:
    """A failing trip report does not affect the vehicle entities."""
    server.responses[api.ACTION_TRIPS] = {"errorCode": 1220, "errorMsg": "no right"}
    entry = make_entry()
    await setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get("sensor.transporter_trips_today").state == "unavailable"
    assert hass.states.get("sensor.transporter_odometer").state == "123456.7"


async def test_auth_failure_starts_reauth(hass, server, make_entry) -> None:
    """Rejected credentials open the reauth dialog."""
    server.responses[api.ACTION_OBJECTS] = {"errorCode": 1106, "errorMsg": "x"}
    entry = make_entry()
    await setup(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert [flow["step_id"] for flow in flows] == ["reauth_confirm"]


async def test_quota_survives_setup_retry(hass, server, make_entry) -> None:
    """A setup retry must not send requests while the quota is exhausted."""
    server.responses[api.ACTION_OBJECTS] = {"errorCode": 8011, "errorMsg": "x"}
    entry = make_entry()
    await setup(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    await hass.config_entries.async_reload(entry.entry_id)
    assert server.count(api.ACTION_OBJECTS) == 1


QUEUE = {"message_queue": True, "trip_report": False}


@pytest.fixture
def fast_queue(monkeypatch):
    """Let the worker run cycle by cycle."""
    cycles: asyncio.Queue[float] = asyncio.Queue()
    go = asyncio.Semaphore(0)

    async def _sleep(delay: float) -> None:
        cycles.put_nowait(delay)
        await go.acquire()

    class _Asyncio:
        sleep = staticmethod(_sleep)

    monkeypatch.setattr(message_queue, "asyncio", _Asyncio)

    async def _cycle(first: bool = False) -> float:
        if not first:
            go.release()
        async with asyncio.timeout(2):
            return await cycles.get()

    return _cycle


async def test_queue_lifecycle(hass, server, make_entry, fast_queue) -> None:
    """The queue is created only if missing, acknowledged and deleted."""
    server.queued[api.ACTION_QUEUE_POP] = [
        {"errorCode": "WFCQ_E0022", "errorMsg": "queue to pop doesn't exist"},
        [
            {
                "objectno": "001",
                "msg_time": "2026-12-27T10:01:00Z",
                "pos_time": "2026-12-27T10:01:00Z",
                "pos_latitude": 51000000,
                "pos_longitude": 12000000,
                "speed": 0,
            },
            {"objectno": "unknown", "msg_time": "2026-12-27T10:01:00Z"},
        ],
    ]
    entry = make_entry(QUEUE)
    await setup(hass, entry)
    assert await fast_queue(first=True) == 20
    assert server.count(api.ACTION_QUEUE_CREATE) == 1
    assert server.count(api.ACTION_QUEUE_ACK) == 0
    assert entry.data["queue_created"] is True

    await fast_queue()
    assert server.count(api.ACTION_QUEUE_ACK) == 1
    tracker = hass.states.get("device_tracker.transporter")
    assert tracker.attributes["latitude"] == 51.0

    # Nothing received, nothing to acknowledge.
    await fast_queue()
    assert server.count(api.ACTION_QUEUE_ACK) == 1

    # A restart does not create it again.
    await hass.config_entries.async_reload(entry.entry_id)
    await fast_queue(first=True)
    assert server.count(api.ACTION_QUEUE_CREATE) == 1

    await hass.config_entries.async_remove(entry.entry_id)
    assert server.count(api.ACTION_QUEUE_DELETE) == 1
    assert server.max_active == 1


async def test_queue_does_not_postpone_polling(
    hass, server, make_entry, fast_queue
) -> None:
    """Pushed updates leave the polling schedule alone."""
    entry = make_entry(QUEUE)
    await setup(hass, entry)
    await fast_queue(first=True)
    scheduled = entry.runtime_data.vehicles._unsub_refresh
    server.queued[api.ACTION_QUEUE_POP] = [
        [{"objectno": "001", "msg_time": "2026-12-27T10:01:00Z", "ign": 0}]
    ]
    await fast_queue()
    assert hass.states.get("binary_sensor.transporter_ignition").state == "off"
    assert entry.runtime_data.vehicles._unsub_refresh is scheduled


async def test_queue_failures(hass, server, make_entry, fast_queue) -> None:
    """The worker backs off, and never re-creates a queue in a loop."""
    missing = {"errorCode": "WFCQ_E0022", "errorMsg": "missing"}
    server.queued[api.ACTION_QUEUE_POP] = [
        TimeoutError(),
        TimeoutError(),
        {"errorCode": 8011, "errorMsg": "quota"},
    ]
    entry = make_entry(QUEUE)
    await setup(hass, entry)
    assert await fast_queue(first=True) == 40
    assert await fast_queue() == 80
    assert await fast_queue() == 160
    api_state = entry.runtime_data.client.state
    api_state.blocked_until.clear()
    server.responses[api.ACTION_QUEUE_POP] = missing
    assert await fast_queue() == 20
    assert await fast_queue() > 10000
    assert server.count(api.ACTION_QUEUE_CREATE) == 1
    # Polling is not affected.
    assert hass.states.get("sensor.transporter_odometer").state == "123456.7"


async def test_queue_full_batch_is_drained(
    hass, server, make_entry, fast_queue
) -> None:
    """A full batch is followed up quickly but within the quota."""
    server.queued[api.ACTION_QUEUE_POP] = [[{"msg_time": "x"}] * 500]
    await setup(hass, make_entry(QUEUE))
    assert await fast_queue(first=True) == 7


async def test_foreign_queue_is_kept(hass, server, make_entry, fast_queue) -> None:
    """A queue this entry did not create is not deleted."""
    entry = make_entry(QUEUE)
    await setup(hass, entry)
    await fast_queue(first=True)
    await hass.config_entries.async_remove(entry.entry_id)
    assert server.count(api.ACTION_QUEUE_DELETE) == 0


async def test_queue_option_off_deletes_queue(hass, server, make_entry) -> None:
    """Switching the option off cleans up on the server."""
    entry = make_entry(queue_created=True)
    await setup(hass, entry)
    assert server.count(api.ACTION_QUEUE_DELETE) == 1
    assert "queue_created" not in entry.data


async def test_diagnostics_and_logs(hass, server, make_entry, caplog) -> None:
    """Neither diagnostics nor the debug log contain secrets."""
    caplog.set_level(logging.DEBUG, logger="custom_components.fleetbridge")
    entry = make_entry({"drivers": True, "trip_report": False})
    await setup(hass, entry)
    server.queued[api.ACTION_OBJECTS] = [{"errorCode": 60, "errorMsg": "General"}]
    await tick(hass, 61)
    dump = json.dumps(
        await async_get_config_entry_diagnostics(hass, entry), default=str
    )
    ours = "\n".join(
        record.getMessage()
        for record in caplog.records
        if record.name.startswith("custom_components.fleetbridge")
    )
    assert ours
    token = "YXBpLXVzZXI6czNjcmV0LXBhc3M="
    for secret in (CREDENTIALS["password"], CREDENTIALS["apikey"], token):
        assert secret not in dump
        assert secret not in ours
    for private in (
        "Erika",
        "Inselstra",
        "51.339",
        "51.5",
        "müller",
        "api-user",
        "Transp",
    ):
        assert private not in dump
