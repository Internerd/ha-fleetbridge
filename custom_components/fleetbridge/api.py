"""Minimal async client for the WEBFLEET.connect CSV/JSON interface.

Account name and API key travel in the query string, user name and password in
the Authorization header. Nothing in this module may therefore log or raise
anything that contains a request URL or request headers: aiohttp exceptions
are reduced to their type name and are never chained.
"""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass, field
import json
import logging
import re
import time
from typing import Any

import aiohttp

_LOGGER = logging.getLogger(__name__)

BASE_URL = "https://csv.webfleet.com/extern"

# The documentation recommends 300 s: giving up earlier leaves the request
# running on the server, which then rejects the next one with error 8015.
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=300, sock_connect=30)

BUSY_RETRIES = 3
BUSY_WAIT = 10

ACTION_OBJECTS = "showObjectReportExtern"
ACTION_TRIPS = "showTripReportExtern"
ACTION_QUEUE_CREATE = "createQueueExtern"
ACTION_QUEUE_DELETE = "deleteQueueExtern"
ACTION_QUEUE_POP = "popQueueMessagesExtern"
ACTION_QUEUE_ACK = "ackQueueMessagesExtern"

# Seconds an action stays blocked after its quota was exceeded. The server only
# lifts the block after a whole interval *without* requests.
QUOTA_WINDOW = {
    ACTION_OBJECTS: 60,
    ACTION_TRIPS: 60,
    ACTION_QUEUE_POP: 60,
    ACTION_QUEUE_ACK: 60,
    ACTION_QUEUE_CREATE: 86400,
    ACTION_QUEUE_DELETE: 86400,
}
QUOTA_MARGIN = 5
ACCOUNT_BLOCKED_WAIT = 900
ANY_ACTION = "*"

QUEUE_CLASS_ALL = 0

ERR_QUOTA = "8011"
ERR_NO_API_ACCESS = "8014"
ERR_BUSY = "8015"
ERR_ACCOUNT_BLOCKED = "1130"
ERR_EMPTY = frozenset({"63", "9198"})
ERR_AUTH = frozenset(
    {
        "1101",  # user does not exist
        "1105",  # password missing
        "1106",  # authentication failed
        "1112",  # user name missing
        "1132",  # account no longer valid
        "1140",  # user no longer valid
        "1143",  # API key invalid
        "1146",  # password expired
        "WFCQ_E0035",  # queue service: authentication failed
        "WFCQ_E0041",  # queue service: account unknown
    }
)
ERR_QUEUE_EXISTS = "WFCQ_E0006"
ERR_QUEUE_MISSING = frozenset({"WFCQ_E0007", "WFCQ_E0022", "WFCQ_E0034", "WFCQ_E0037"})

_PLAIN_ERROR = re.compile(r"^\s*(\d{1,5}|WFCQ\w*_E\d{4})\s*,\s*(.*)$", re.DOTALL)


class FleetApiError(Exception):
    """A request failed."""

    def __init__(self, message: str, code: str | None = None) -> None:
        """Store the server's error code next to the message."""
        super().__init__(message)
        self.code = code


class FleetConnectionError(FleetApiError):
    """The service could not be reached or sent something unusable."""


class FleetAuthError(FleetApiError):
    """The credentials were rejected."""


class FleetAccessError(FleetAuthError):
    """The credentials are fine, but the user may not use the interface."""


class FleetQuotaError(FleetApiError):
    """The request quota is exhausted."""

    def __init__(self, message: str, retry_after: float, code: str | None) -> None:
        """Store how long the action stays blocked."""
        super().__init__(message, code)
        self.retry_after = retry_after


class FleetQueueMissingError(FleetApiError):
    """The message queue does not exist (any more)."""


@dataclass
class AccountState:
    """State shared by all clients of one account/user pair.

    The server refuses overlapping requests of the same user, and its quotas
    outlive a reload of the config entry, so neither may live in the client.
    """

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    blocked_until: dict[str, float] = field(default_factory=dict)

    def block(self, action: str, seconds: float) -> None:
        """Do not send this action for the given time."""
        self.blocked_until[action] = time.monotonic() + seconds

    def remaining(self, action: str) -> float:
        """Return how many seconds the action is still blocked."""
        until = max(
            self.blocked_until.get(action, 0.0),
            self.blocked_until.get(ANY_ACTION, 0.0),
        )
        return max(0.0, until - time.monotonic())


class FleetClient:
    """Client for one account/user pair."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        state: AccountState,
        *,
        account: str,
        username: str,
        password: str,
        apikey: str,
        lang: str,
    ) -> None:
        """Initialize the client."""
        self.state = state
        self._session = session
        self._secrets = (password, apikey, username, account)
        token = base64.b64encode(f"{username}:{password}".encode()).decode()
        self._headers = {"Authorization": f"Basic {token}"}
        self._params = {
            "account": account,
            "apikey": apikey,
            "lang": lang,
            "outputformat": "json",
            "useISO8601": "true",
            "useUTF8": "true",
        }

    async def async_get_objects(self, columns: list[str]) -> list[dict[str, Any]]:
        """Return the current state of all objects."""
        return await self._async_request(
            ACTION_OBJECTS, {"columnfilter": ",".join(columns)}
        )

    async def async_get_trips_today(self, columns: list[str]) -> list[dict[str, Any]]:
        """Return all trips that ended today."""
        return await self._async_request(
            ACTION_TRIPS, {"range_pattern": "d0", "columnfilter": ",".join(columns)}
        )

    async def async_create_queue(self) -> bool:
        """Create the message queue; return False if it already existed."""
        try:
            await self._async_queue_request(ACTION_QUEUE_CREATE)
        except FleetApiError as err:
            if err.code == ERR_QUEUE_EXISTS:
                return False
            raise
        return True

    async def async_delete_queue(self) -> None:
        """Delete the message queue; a missing queue is not an error."""
        try:
            await self._async_queue_request(ACTION_QUEUE_DELETE)
        except FleetQueueMissingError:
            _LOGGER.debug("The message queue was already gone")

    async def async_pop_messages(self) -> list[dict[str, Any]]:
        """Return pending messages; they come back until acknowledged."""
        return await self._async_queue_request(ACTION_QUEUE_POP)

    async def async_ack_messages(self) -> None:
        """Acknowledge the messages of the previous pop."""
        await self._async_queue_request(ACTION_QUEUE_ACK)

    async def _async_queue_request(self, action: str) -> list[dict[str, Any]]:
        return await self._async_request(action, {"msgclass": str(QUEUE_CLASS_ALL)})

    async def _async_request(
        self, action: str, params: dict[str, str]
    ) -> list[dict[str, Any]]:
        """Send one request, strictly serialised per user."""
        async with self.state.lock:
            for attempt in range(BUSY_RETRIES + 1):
                if remaining := self.state.remaining(action):
                    raise FleetQuotaError(
                        f"{action} is paused for another {remaining:.0f} s",
                        remaining,
                        None,
                    )
                try:
                    records = await self._async_send(action, params)
                except FleetApiError as err:
                    if err.code != ERR_BUSY or attempt == BUSY_RETRIES:
                        raise
                    _LOGGER.debug("User is busy, retrying %s", action)
                    await asyncio.sleep(BUSY_WAIT)
                else:
                    _LOGGER.debug("%s returned %d records", action, len(records))
                    return records
        raise AssertionError("unreachable")

    async def _async_send(
        self, action: str, params: dict[str, str]
    ) -> list[dict[str, Any]]:
        try:
            async with self._session.get(
                BASE_URL,
                params={**self._params, "action": action, **params},
                headers=self._headers,
                timeout=REQUEST_TIMEOUT,
            ) as response:
                status = response.status
                header_code = response.headers.get("X-Webfleet-Errorcode")
                header_message = response.headers.get("X-Webfleet-Errormessage", "")
                body = await response.text(errors="replace")
        except (aiohttp.ClientError, TimeoutError) as err:
            # str(err) may contain the URL and with it the API key.
            raise FleetConnectionError(
                f"{action} failed: {type(err).__name__}"
            ) from None

        payload: Any = None
        if body.strip():
            try:
                payload = json.loads(body)
            except ValueError:
                payload = body

        code, message = _extract_error(payload)
        if header_code:
            code, message = header_code.strip(), message or header_message
        if code is not None:
            if code in ERR_EMPTY:
                return []
            raise self._error(action, code, message)

        if status in (401, 403):
            raise FleetAuthError(f"{action} failed: HTTP {status}", str(status))
        if status != 200:
            raise FleetConnectionError(f"{action} failed: HTTP {status}")
        if payload is None:
            return []
        if isinstance(payload, dict):
            return [payload]
        if isinstance(payload, list):
            return [record for record in payload if isinstance(record, dict)]
        raise FleetConnectionError(f"{action} returned an unexpected response")

    def _error(self, action: str, code: str, message: str) -> FleetApiError:
        """Turn a server error code into the matching exception."""
        for secret in self._secrets:
            if secret:
                message = message.replace(secret, "***")
        text = f"{action} failed: {message.strip()[:200]} ({code})"

        if code == ERR_QUOTA:
            seconds = QUOTA_WINDOW[action] + QUOTA_MARGIN
            self.state.block(action, seconds)
            return FleetQuotaError(text, seconds, code)
        if code == ERR_ACCOUNT_BLOCKED:
            self.state.block(ANY_ACTION, ACCOUNT_BLOCKED_WAIT)
            return FleetQuotaError(text, ACCOUNT_BLOCKED_WAIT, code)
        if code == ERR_NO_API_ACCESS:
            return FleetAccessError(text, code)
        if code in ERR_AUTH:
            return FleetAuthError(text, code)
        if code in ERR_QUEUE_MISSING:
            return FleetQueueMissingError(text, code)
        return FleetApiError(text, code)


def _extract_error(payload: Any) -> tuple[str | None, str]:
    """Find an error in a response body.

    Errors are documented as plain text ("8011,Request quota reached"), but
    JSON requests are answered with an errorCode/errorMsg object.
    """
    if isinstance(payload, str):
        if match := _PLAIN_ERROR.match(payload):
            return match[1], match[2]
        return None, ""
    if isinstance(payload, list) and len(payload) == 1:
        payload = payload[0]
    if isinstance(payload, dict) and payload.get("errorCode") not in (None, "", 0, "0"):
        return str(payload["errorCode"]).strip(), str(payload.get("errorMsg", ""))
    return None, ""
