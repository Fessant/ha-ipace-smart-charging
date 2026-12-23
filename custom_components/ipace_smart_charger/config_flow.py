"""Config flow with smart entity auto-detection for Jaguar I-PACE Smart Charging."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import HomeAssistant, callback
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
    VALID_PLUGGED_STATES,
    CONF_CAR_12V_VOLTAGE_SENSOR,
    CONF_ESS_POWER_SENSOR,
)


def _match_entity(
    hass: HomeAssistant,
    domain: str,
    keywords: tuple[str, ...],
    *,
    device_class: str | None = None,
    exclude_keywords: tuple[str, ...] = ("estimated_battery", "target_soc", "ess_min"),
    fallback_first: bool = False,
) -> str | None:
    """Find best matching entity_id by keywords and device_class."""
    states = hass.states.async_all(domain)
    candidates: list[str] = []

    for st in states:
        eid = st.entity_id.lower()
        name = str(st.attributes.get("friendly_name", "")).lower()
        if any(ex in eid or ex in name for ex in exclude_keywords):
            continue
        if device_class and st.attributes.get("device_class") != device_class:
            continue
        candidates.append(st.entity_id)

    for kw in keywords:
        for eid in candidates:
            st = hass.states.get(eid)
            name = str(st.attributes.get("friendly_name", "")).lower() if st else ""
            if kw in eid.lower() or kw in name:
                return eid

    return candidates[0] if (fallback_first and candidates) else None


def _detect_connector_sensor(hass: HomeAssistant) -> str | None:
    """Find OCPP / EVSE connector status sensor by name or state values."""
    all_valid = VALID_PLUGGED_STATES | {"Available", "Unavailable", "Faulted"}
    for st in hass.states.async_all("sensor"):
        if st.state in all_valid:
            return st.entity_id
    return _match_entity(
        hass,
        "sensor",
        ("status_connector", "connector_status", "connector", "charger_status", "evse_status"),
    )


def _detect_notify_service(hass: HomeAssistant) -> str:
    """Return first mobile_app notify service if available."""
    notify_services = hass.services.async_services().get("notify", {})
    for srv in notify_services:
        if srv.startswith("mobile_app_"):
            return srv
    return ""


def _with_suggested(schema_dict: dict[Any, Any], suggestions: dict[str, Any]) -> vol.Schema:
    """Attach suggested_value defaults to optional and required schema keys."""
    new_schema: dict[Any, Any] = {}
    for key, val in schema_dict.items():
        key_name = key.schema
        suggested = suggestions.get(key_name)
        if suggested:
            if isinstance(key, vol.Required):
                new_key = vol.Required(key_name, description={"suggested_value": suggested})
            else:
                new_key = vol.Optional(key_name, description={"suggested_value": suggested})
            new_schema[new_key] = val
        else:
            new_schema[key] = val
    return vol.Schema(new_schema)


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
        errors: dict[str, str] = {}

        if user_input is not None:
            if not user_input.get(CONF_CAR_BATTERY_SENSOR):
                errors[CONF_CAR_BATTERY_SENSOR] = "missing_car_battery"
            else:
                self._data.update(user_input)
                return await self.async_step_charger()

        suggestions = {
            CONF_CAR_BATTERY_SENSOR: _match_entity(
                self.hass,
                "sensor",
                ("i_pace", "ipace", "jaguar", "jlr", "ev_battery"),
                device_class="battery",
                exclude_keywords=("estimated_battery", "target_soc", "ess", "deye", "inverter", "phone", "pixel", "iphone"),
                fallback_first=True,
            ),
            CONF_CAR_12V_VOLTAGE_SENSOR: _match_entity(
                self.hass,
                "sensor",
                ("12v", "12_v", "auxiliary_battery", "starter_battery"),
                device_class="voltage",
                exclude_keywords=("grid", "deye", "inverter", "pv", "solar", "12v_battery_stats"),
            ),
            CONF_WEATHER_ENTITY: _match_entity(
                self.hass,
                "weather",
                ("home", "forecast", "golovna"),
                fallback_first=True,
            ),
            CONF_MOBILE_NOTIFY_SERVICE: _detect_notify_service(self.hass),
        }

        if not self.hass.states.async_all("sensor"):
            errors["base"] = "no_car_integration"

        raw_schema = {
            vol.Required(CONF_CAR_BATTERY_SENSOR): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor", device_class="battery")
            ),
            vol.Optional(CONF_CAR_12V_VOLTAGE_SENSOR): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor", device_class="voltage")
            ),
            vol.Optional(CONF_WEATHER_ENTITY): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="weather")
            ),
            vol.Optional(CONF_MOBILE_NOTIFY_SERVICE, default=""): selector.TextSelector(),
        }

        return self.async_show_form(
            step_id="user",
            data_schema=_with_suggested(raw_schema, suggestions),
            errors=errors,
        )

    async def async_step_charger(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Step 2: EV Charger (OCPP / Wallbox)."""
        errors: dict[str, str] = {}

        if user_input is not None:
            if not user_input.get(CONF_CHARGER_SWITCH) or not user_input.get(CONF_CHARGER_CURRENT_NUMBER):
                errors["base"] = "missing_charger_entities"
            else:
                self._data.update(user_input)
                return await self.async_step_grid()

        charger_kw = ("schneider", "charge", "charger", "ocpp", "wallbox", "evse", "abb", "feyree")
        suggestions = {
            CONF_CHARGER_SWITCH: _match_entity(
                self.hass,
                "switch",
                ("charge_control", "charging", "charge", "ocpp", "evse"),
                exclude_keywords=("night_tariff", "weekend_auto", "manual_schedule"),
                fallback_first=True,
            ),
            CONF_CHARGER_CURRENT_NUMBER: _match_entity(
                self.hass,
                "number",
                ("maximum_current", "max_current", "charge_current", "current_limit", "amperage"),
                exclude_keywords=("i_pace_max_grid", "warmup_boost"),
                fallback_first=True,
            ),
            CONF_CHARGER_STATUS_SENSOR: _detect_connector_sensor(self.hass),
            CONF_CHARGER_ENERGY_SENSOR: _match_entity(
                self.hass,
                "sensor",
                ("energy_active_import", "session_energy", "charged_energy", "schneider", "ocpp", "wallbox"),
                device_class="energy",
            ),
            CONF_CHARGER_CURRENT_SENSOR: _match_entity(
                self.hass,
                "sensor",
                ("current_import", "charging_current", *charger_kw),
                device_class="current",
            ),
        }

        if not self.hass.states.async_all("switch"):
            errors["base"] = "no_charger_integration"

        raw_schema = {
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

        return self.async_show_form(
            step_id="charger",
            data_schema=_with_suggested(raw_schema, suggestions),
            errors=errors,
        )

    async def async_step_grid(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Step 3: Grid & Inverter / Home Battery (Optional)."""
        if user_input is not None:
            self._data.update(user_input)
            return await self.async_step_schedule()

        car_battery = self._data.get(CONF_CAR_BATTERY_SENSOR, "")
        suggestions = {
            CONF_GRID_VOLTAGE_SENSOR: _match_entity(
                self.hass,
                "sensor",
                ("grid_l1_voltage", "grid_voltage", "ac_voltage", "l1_voltage", "deye", "voltage"),
                device_class="voltage",
                exclude_keywords=("battery", "dc", "pv", "solar", "12v", "grid_voltage_6h", "grid_voltage_min"),
            ),
            CONF_GRID_POWER_SENSOR: _match_entity(
                self.hass,
                "sensor",
                ("grid_power", "grid_import", "ac_input_power", "deye_grid", "total_grid"),
                device_class="power",
                exclude_keywords=("pv", "solar", "battery", "load", "schneider", "estimated_grid_capacity"),
            ),
            CONF_ESS_BATTERY_SENSOR: _match_entity(
                self.hass,
                "sensor",
                ("deye_battery", "ess_battery", "inverter_battery", "home_battery", "bms_soc"),
                device_class="battery",
                exclude_keywords=("i_pace", "ipace", "jaguar", "jlr", "phone", "pixel", car_battery.lower()),
            ),
            CONF_ESS_POWER_SENSOR: _match_entity(
                self.hass,
                "sensor",
                ("deye_battery_power", "ess_battery_power", "battery_power", "inverter_battery_power"),
                device_class="power",
                exclude_keywords=("grid", "pv", "solar", "load", "schneider", "charger_power"),
            ),
        }

        raw_schema = {
            vol.Optional(CONF_GRID_VOLTAGE_SENSOR): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor", device_class="voltage")
            ),
            vol.Optional(CONF_GRID_POWER_SENSOR): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor", device_class="power")
            ),
            vol.Optional(CONF_ESS_BATTERY_SENSOR): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor", device_class="battery")
            ),
            vol.Optional(CONF_ESS_POWER_SENSOR): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor", device_class="power")
            ),
        }

        return self.async_show_form(
            step_id="grid",
            data_schema=_with_suggested(raw_schema, suggestions),
        )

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

        suggestions = {
            CONF_OUTAGES_CALENDAR: _match_entity(
                self.hass,
                "calendar",
                ("svitlo", "outage", "schedule", "power", "yasno", "dtek"),
                fallback_first=True,
            ),
        }

        raw_schema = {
            vol.Optional(CONF_OUTAGES_CALENDAR): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="calendar")
            ),
        }

        return self.async_show_form(
            step_id="schedule",
            data_schema=_with_suggested(raw_schema, suggestions),
        )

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
                    CONF_CAR_12V_VOLTAGE_SENSOR,
                    description={"suggested_value": current.get(CONF_CAR_12V_VOLTAGE_SENSOR)},
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="voltage")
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
                    CONF_ESS_POWER_SENSOR,
                    description={"suggested_value": current.get(CONF_ESS_POWER_SENSOR)},
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="power")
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