"""A scriptable stand-in for the WEBFLEET.connect server."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Callable
import json
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL

from custom_components.fleetbridge import api
from custom_components.fleetbridge.const import DOMAIN

CREDENTIALS = {
    "account": "müller-gmbh",
    "username": "api-user",
    "password": "s3cret-pass",
    "apikey": "11111111-2222-3333-4444-555555555555",
}


def vehicle(uid: str = "1-100-A", **overrides: Any) -> dict[str, Any]:
    """Return an object report record; None removes a field."""
    record = {
        "objectuid": uid,
        "objectno": "001",
        "objectname": "Transporter",
        "objecttype": "van",
        "deleted": False,
        "msgtime": "2026-12-27T10:00:00Z",
        "latitude_mdeg": 51339695,
        "longitude_mdeg": 12373074,
        "postext": "Inselstraße 22, 04103 Leipzig",
        "pos_time": "2026-12-27T10:00:00Z",
        "speed": "48",
        "course": 90,
        "status": "A",
        "odometer": "1234567",
        "fuellevel": 755,
        "ignition": 1,
        "standstill": 0,
        "tripmode": 2,
        "driver": "D1",
        "drivername": "Erika Muster",
        "driver_currentworkstate": 4,
        "dest_text": "Kunde",
        "dest_latitude": 51500000,
        "dest_longitude": 12500000,
        "dest_eta": "2026-12-27T11:00:00Z",
        "dest_distance": "12500",
        **overrides,
    }
    return {key: value for key, value in record.items() if value is not None}


class FakeServer:
    """Answers requests from per-action handlers and records the calls."""

    def __init__(self) -> None:
        """Start with one vehicle and no trips."""
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.headers: list[dict[str, str]] = []
        self.responses: dict[str, Any] = {
            api.ACTION_OBJECTS: [vehicle()],
            api.ACTION_TRIPS: [],
        }
        self.queued: dict[str, list[Any]] = defaultdict(list)
        self.active = 0
        self.max_active = 0

    def count(self, action: str) -> int:
        """Return how often an action was called."""
        return sum(name == action for name, _ in self.calls)

    async def handle(self, method: str, url: URL, data: Any) -> Any:
        """Answer one request."""
        params = dict(url.query)
        action = params["action"]
        self.calls.append((action, params))
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        await asyncio.sleep(0)
        self.active -= 1

        queued = self.queued[action]
        answer = queued.pop(0) if queued else self.responses.get(action, [])
        if isinstance(answer, Callable):
            answer = answer()
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, AiohttpClientMockResponse):
            return answer
        text = answer if isinstance(answer, str) else json.dumps(answer)
        return AiohttpClientMockResponse(method, url, text=text)


@pytest.fixture(autouse=True)
def _enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load the integration from this repository."""


@pytest.fixture(autouse=True)
def _no_busy_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api, "BUSY_WAIT", 0)


@pytest.fixture
def server(aioclient_mock: AiohttpClientMocker) -> FakeServer:
    """Replace the real server."""
    fake = FakeServer()
    aioclient_mock.get(api.BASE_URL, side_effect=fake.handle)
    return fake


@pytest.fixture
def make_entry(hass) -> Callable[..., MockConfigEntry]:
    """Create config entries."""

    def _make(options: dict[str, Any] | None = None, **data: Any) -> MockConfigEntry:
        entry = MockConfigEntry(
            domain=DOMAIN,
            title=CREDENTIALS["account"],
            unique_id=CREDENTIALS["account"],
            data={**CREDENTIALS, **data},
            options=options or {},
        )
        entry.add_to_hass(hass)
        return entry

    return _make
