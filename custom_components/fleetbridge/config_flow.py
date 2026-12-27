"""Config, reauthentication and options flow."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
import voluptuous as vol

from . import create_client
from .api import FleetAccessError, FleetApiError, FleetAuthError, FleetQuotaError
from .const import (
    CONF_ACCOUNT,
    CONF_API_KEY,
    DOMAIN,
    MAX_QUEUE_INTERVAL,
    MAX_SCAN_INTERVAL,
    MIN_QUEUE_INTERVAL,
    MIN_SCAN_INTERVAL,
    OPT_DRIVERS,
    OPT_HIDE_PRIVATE,
    OPT_QUEUE,
    OPT_QUEUE_INTERVAL,
    OPT_SCAN_INTERVAL,
    OPT_TRIPS,
)
from .coordinator import get_options
from .models import BASE_COLUMNS

_LOGGER = logging.getLogger(__name__)

SECRET = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))

USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_ACCOUNT): TextSelector(),
        vol.Required(CONF_USERNAME): TextSelector(),
        vol.Required(CONF_PASSWORD): SECRET,
        vol.Required(CONF_API_KEY): SECRET,
    }
)
REAUTH_SCHEMA = vol.Schema(
    {vol.Optional(CONF_PASSWORD): SECRET, vol.Optional(CONF_API_KEY): SECRET}
)


def _interval(minimum: int, maximum: int) -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(
            min=minimum,
            max=maximum,
            step=1,
            unit_of_measurement="s",
            mode=NumberSelectorMode.BOX,
        )
    )


OPTIONS_SCHEMA = vol.Schema(
    {
        vol.Required(OPT_SCAN_INTERVAL): _interval(
            MIN_SCAN_INTERVAL, MAX_SCAN_INTERVAL
        ),
        vol.Required(OPT_TRIPS): BooleanSelector(),
        vol.Required(OPT_DRIVERS): BooleanSelector(),
        vol.Required(OPT_HIDE_PRIVATE): BooleanSelector(),
        vol.Required(OPT_QUEUE): BooleanSelector(),
        vol.Required(OPT_QUEUE_INTERVAL): _interval(
            MIN_QUEUE_INTERVAL, MAX_QUEUE_INTERVAL
        ),
    }
)


class FleetBridgeConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle setup and reauthentication."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> FleetBridgeOptionsFlow:
        """Return the options flow."""
        return FleetBridgeOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the credentials and test them."""
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {
                **user_input,
                CONF_ACCOUNT: user_input[CONF_ACCOUNT].strip(),
                CONF_USERNAME: user_input[CONF_USERNAME].strip(),
                CONF_API_KEY: user_input[CONF_API_KEY].strip(),
            }
            await self.async_set_unique_id(data[CONF_ACCOUNT].casefold())
            self._abort_if_unique_id_configured()
            if error := await self._async_validate(data):
                errors["base"] = error
            else:
                return self.async_create_entry(title=data[CONF_ACCOUNT], data=data)
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start reauthentication after the credentials were rejected."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new password and/or API key; empty fields stay as they are."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            updates = {
                key: value.strip() if key == CONF_API_KEY else value
                for key, value in user_input.items()
                if value
            }
            error = await self._async_validate({**entry.data, **updates})
            if error is None:
                return self.async_update_reload_and_abort(entry, data_updates=updates)
            errors["base"] = error
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=REAUTH_SCHEMA,
            description_placeholders={
                "account": entry.data[CONF_ACCOUNT],
                "username": entry.data[CONF_USERNAME],
            },
            errors=errors,
        )

    async def _async_validate(self, data: Mapping[str, Any]) -> str | None:
        """Return an error key, or None if the credentials work."""
        try:
            objects = await create_client(self.hass, data).async_get_objects(
                BASE_COLUMNS[:3]
            )
        except FleetAccessError:
            return "no_api_access"
        except FleetAuthError:
            return "invalid_auth"
        except FleetQuotaError:
            return "quota"
        except FleetApiError as err:
            _LOGGER.warning("Could not verify the credentials: %s", err)
            return "cannot_connect"
        return None if objects else "no_vehicles"


class FleetBridgeOptionsFlow(OptionsFlowWithReload):
    """Handle the options."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show and store the options."""
        if user_input is not None:
            # Number selectors return floats.
            for key in (OPT_SCAN_INTERVAL, OPT_QUEUE_INTERVAL):
                user_input[key] = int(user_input[key])
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                OPTIONS_SCHEMA, get_options(self.config_entry)
            ),
        )
