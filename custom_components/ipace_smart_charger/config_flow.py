"""Config flow for Jaguar I-PACE Smart Charging integration."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import selector

from .const import (
    CONF_CAR_BATTERY_SENSOR,
    CONF_CHARGER_CURRENT_NUMBER,
    CONF_CHARGER_CURRENT_SENSOR,
    CONF_CHARGER_ENERGY_SENSOR,
    CONF_CHARGER_STATUS_SENSOR,
    CONF_CHARGER_SWITCH,
    CONF_ESS_BATTERY_SENSOR,
    CONF_GRID_POWER_SENSOR,
    CONF_GRID_VOLTAGE_SENSOR,
    CONF_MOBILE_NOTIFY_SERVICE,
    CONF_OUTAGES_CALENDAR,
    CONF_WEATHER_ENTITY,
    DOMAIN,
)


class IpaceSmartChargerConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Jaguar I-PACE Smart Charging."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the config flow."""
        self._data: dict[str, Any] = {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Step 1: Car, Weather & Mobile App."""
        if user_input is not None:
            self._data.update(user_input)
            return await self.async_step_charger()

        schema = vol.Schema(
            {
                vol.Required(CONF_CAR_BATTERY_SENSOR): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="battery")
                ),
                vol.Optional(CONF_WEATHER_ENTITY): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="weather")
                ),
                vol.Optional(CONF_MOBILE_NOTIFY_SERVICE, default=""): selector.TextSelector(),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema)

    async def async_step_charger(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Step 2: EV Charger (OCPP / Wallbox)."""
        if user_input is not None:
            self._data.update(user_input)
            return await self.async_step_grid()

        schema = vol.Schema(
            {
                vol.Required(CONF_CHARGER_SWITCH): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="switch")
                ),
                vol.Required(CONF_CHARGER_CURRENT_NUMBER): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="number")
                ),
                vol.Required(CONF_CHARGER_STATUS_SENSOR): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor")
                ),
                vol.Optional(CONF_CHARGER_ENERGY_SENSOR): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="energy")
                ),
                vol.Optional(CONF_CHARGER_CURRENT_SENSOR): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="current")
                ),
            }
        )
        return self.async_show_form(step_id="charger", data_schema=schema)

    async def async_step_grid(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Step 3: Grid & Inverter / Home Battery (Optional)."""
        if user_input is not None:
            self._data.update(user_input)
            return await self.async_step_schedule()

        schema = vol.Schema(
            {
                vol.Optional(CONF_GRID_VOLTAGE_SENSOR): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="voltage")
                ),
                vol.Optional(CONF_GRID_POWER_SENSOR): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="power")
                ),
                vol.Optional(CONF_ESS_BATTERY_SENSOR): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="battery")
                ),
            }
        )
        return self.async_show_form(step_id="grid", data_schema=schema)

    async def async_step_schedule(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Step 4: Outages Calendar (Optional)."""
        if user_input is not None:
            self._data.update(user_input)
            return self.async_create_entry(
                title="Jaguar I-PACE Smart Charging",
                data=self._data,
            )

        schema = vol.Schema(
            {
                vol.Optional(CONF_OUTAGES_CALENDAR): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="calendar")
                ),
            }
        )
        return self.async_show_form(step_id="schedule", data_schema=schema)

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> IpaceSmartChargerOptionsFlow:
        """Return the options flow."""
        return IpaceSmartChargerOptionsFlow(config_entry)


class IpaceSmartChargerOptionsFlow(config_entries.OptionsFlow):
    """Handle options flow to reconfigure sensors later."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        """Initialize options flow."""
        self.config_entry = config_entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Manage the options."""
        current = {**self.config_entry.data, **self.config_entry.options}
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_CAR_BATTERY_SENSOR,
                    default=current.get(CONF_CAR_BATTERY_SENSOR),
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="battery")
                ),
                vol.Optional(
                    CONF_WEATHER_ENTITY,
                    description={"suggested_value": current.get(CONF_WEATHER_ENTITY)},
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="weather")
                ),
                vol.Optional(
                    CONF_MOBILE_NOTIFY_SERVICE,
                    default=current.get(CONF_MOBILE_NOTIFY_SERVICE, ""),
                ): selector.TextSelector(),
                vol.Required(
                    CONF_CHARGER_SWITCH,
                    default=current.get(CONF_CHARGER_SWITCH),
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="switch")
                ),
                vol.Required(
                    CONF_CHARGER_CURRENT_NUMBER,
                    default=current.get(CONF_CHARGER_CURRENT_NUMBER),
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="number")
                ),
                vol.Required(
                    CONF_CHARGER_STATUS_SENSOR,
                    default=current.get(CONF_CHARGER_STATUS_SENSOR),
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor")
                ),
                vol.Optional(
                    CONF_CHARGER_ENERGY_SENSOR,
                    description={"suggested_value": current.get(CONF_CHARGER_ENERGY_SENSOR)},
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="energy")
                ),
                vol.Optional(
                    CONF_CHARGER_CURRENT_SENSOR,
                    description={"suggested_value": current.get(CONF_CHARGER_CURRENT_SENSOR)},
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="current")
                ),
                vol.Optional(
                    CONF_GRID_VOLTAGE_SENSOR,
                    description={"suggested_value": current.get(CONF_GRID_VOLTAGE_SENSOR)},
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="voltage")
                ),
                vol.Optional(
                    CONF_GRID_POWER_SENSOR,
                    description={"suggested_value": current.get(CONF_GRID_POWER_SENSOR)},
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="power")
                ),
                vol.Optional(
                    CONF_ESS_BATTERY_SENSOR,
                    description={"suggested_value": current.get(CONF_ESS_BATTERY_SENSOR)},
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="battery")
                ),
                vol.Optional(
                    CONF_OUTAGES_CALENDAR,
                    description={"suggested_value": current.get(CONF_OUTAGES_CALENDAR)},
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="calendar")
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
