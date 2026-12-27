"""Tests for the config, reauth and options flow."""

from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType, InvalidData
import pytest

from custom_components.fleetbridge import api
from custom_components.fleetbridge.const import DEFAULT_OPTIONS, DOMAIN

from .conftest import CREDENTIALS


async def submit_user(hass):
    """Run the user step."""
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert flow["type"] is FlowResultType.FORM
    return await hass.config_entries.flow.async_configure(
        flow["flow_id"], dict(CREDENTIALS)
    )


async def test_user(hass, server) -> None:
    """Valid credentials create an entry; the account is unique."""
    result = await submit_user(hass)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == CREDENTIALS
    await hass.async_block_till_done(wait_background_tasks=True)
    result = await submit_user(hass)
    assert result["reason"] == "already_configured"


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        ({"errorCode": 1106, "errorMsg": "x"}, "invalid_auth"),
        ({"errorCode": 8014, "errorMsg": "x"}, "no_api_access"),
        ({"errorCode": 8011, "errorMsg": "x"}, "quota"),
        ("<html>", "cannot_connect"),
        ([], "no_vehicles"),
    ],
)
async def test_user_errors(hass, server, answer, error) -> None:
    """Errors are shown and the flow can be continued."""
    server.queued[api.ACTION_OBJECTS] = [answer]
    result = await submit_user(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}


async def test_reauth(hass, server, make_entry) -> None:
    """Only the fields that were filled in are replaced."""
    entry = make_entry()
    flow = await entry.start_reauth_flow(hass)
    server.queued[api.ACTION_OBJECTS] = [{"errorCode": 1106, "errorMsg": "x"}]
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"password": "wrong"}
    )
    assert flow["errors"] == {"base": "invalid_auth"}
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"password": "new"}
    )
    assert flow["reason"] == "reauth_successful"
    assert entry.data == {**CREDENTIALS, "password": "new"}
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_options(hass, server, make_entry) -> None:
    """Options are stored and applied by a reload."""
    entry = make_entry()
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            flow["flow_id"], {**DEFAULT_OPTIONS, "scan_interval": 30}
        )
    result = await hass.config_entries.options.async_configure(
        flow["flow_id"], {**DEFAULT_OPTIONS, "scan_interval": 120.0, "drivers": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.options["scan_interval"] == 120
    assert isinstance(entry.options["scan_interval"], int)
    assert entry.runtime_data.vehicles.update_interval.total_seconds() == 120
    assert hass.states.get("sensor.transporter_driver") is not None
