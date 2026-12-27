"""Tests for the API client."""

import asyncio
import base64

import aiohttp
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMockResponse,
)
from yarl import URL

from custom_components.fleetbridge import api

from .conftest import CREDENTIALS


@pytest.fixture
def client(hass, server):
    """Return a client that talks to the fake server."""
    return api.FleetClient(
        async_get_clientsession(hass), api.AccountState(), lang="de", **CREDENTIALS
    )


async def test_request(client, server, aioclient_mock) -> None:
    """Credentials go to the right places."""
    assert len(await client.async_get_objects(["objectuid", "speed"])) == 1
    _, params = server.calls[0]
    assert params == {
        "account": CREDENTIALS["account"],
        "apikey": CREDENTIALS["apikey"],
        "action": "showObjectReportExtern",
        "lang": "de",
        "outputformat": "json",
        "useISO8601": "true",
        "useUTF8": "true",
        "columnfilter": "objectuid,speed",
    }
    headers = aioclient_mock.mock_calls[0][3]
    token = headers["Authorization"].removeprefix("Basic ")
    assert base64.b64decode(token).decode() == "api-user:s3cret-pass"


@pytest.mark.parametrize(
    ("answer", "error", "code"),
    [
        ({"errorCode": 1106, "errorMsg": "nope"}, api.FleetAuthError, "1106"),
        ([{"errorCode": "1143", "errorMsg": "nope"}], api.FleetAuthError, "1143"),
        ("8014,External requests not allowed", api.FleetAccessError, "8014"),
        ({"errorCode": "60", "errorMsg": "General"}, api.FleetApiError, "60"),
        ("WFCQ_E0022, queue to pop", api.FleetQueueMissingError, "WFCQ_E0022"),
        ("<html>oops</html>", api.FleetConnectionError, None),
    ],
)
async def test_errors(client, server, answer, error, code) -> None:
    """All documented error formats are understood."""
    server.responses[api.ACTION_OBJECTS] = answer
    with pytest.raises(error) as info:
        await client.async_get_objects([])
    assert type(info.value) is error
    assert info.value.code == code


async def test_error_header(client, server) -> None:
    """An error may also be announced in the response headers."""
    server.responses[api.ACTION_OBJECTS] = AiohttpClientMockResponse(
        "get", URL(api.BASE_URL), text="", headers={"X-Webfleet-Errorcode": "1106"}
    )
    with pytest.raises(api.FleetAuthError):
        await client.async_get_objects([])


@pytest.mark.parametrize("answer", ["", "[]", "63,document is empty"])
async def test_empty(client, server, answer) -> None:
    """No data is not an error."""
    server.responses[api.ACTION_OBJECTS] = answer
    assert await client.async_get_objects([]) == []


async def test_quota_blocks_without_requests(client, server) -> None:
    """After 8011 nothing is sent until the window has passed."""
    server.queued[api.ACTION_OBJECTS] = [{"errorCode": 8011, "errorMsg": "quota"}]
    with pytest.raises(api.FleetQuotaError):
        await client.async_get_objects([])
    with pytest.raises(api.FleetQuotaError) as info:
        await client.async_get_objects([])
    assert 60 < info.value.retry_after <= 65
    assert server.count(api.ACTION_OBJECTS) == 1
    # Quotas are per action.
    assert await client.async_get_trips_today([]) == []

    client.state.blocked_until[api.ACTION_OBJECTS] = 0
    assert await client.async_get_objects([])


async def test_busy_is_retried(client, server) -> None:
    """Error 8015 is temporary."""
    busy = {"errorCode": 8015, "errorMsg": "busy"}
    server.queued[api.ACTION_OBJECTS] = [busy, busy]
    assert await client.async_get_objects([])
    assert server.count(api.ACTION_OBJECTS) == 3


async def test_requests_never_overlap(client, server) -> None:
    """The server rejects parallel requests of one user."""
    await asyncio.gather(
        client.async_get_objects([]),
        client.async_get_trips_today([]),
        client.async_pop_messages(),
        client.async_ack_messages(),
    )
    assert len(server.calls) == 4
    assert server.max_active == 1


async def test_secrets_stay_out_of_errors(client, server) -> None:
    """Neither exceptions nor server messages expose credentials."""
    url = URL(api.BASE_URL).with_query(apikey=CREDENTIALS["apikey"])
    server.queued[api.ACTION_OBJECTS] = [
        aiohttp.InvalidURL(url),
        {"errorCode": 1, "errorMsg": f"bad key {CREDENTIALS['apikey']}"},
    ]
    for _ in range(2):
        with pytest.raises(api.FleetApiError) as info:
            await client.async_get_objects([])
        assert CREDENTIALS["apikey"] not in str(info.value)
        assert info.value.__suppress_context__ or info.value.__context__ is None
