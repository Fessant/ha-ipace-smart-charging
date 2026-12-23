"""The Jaguar I-PACE Smart Charging integration."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import voluptuous as vol
import yaml

from homeassistant.components.frontend import async_register_built_in_panel
from homeassistant.components.lovelace import dashboard as lovelace_dashboard
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers.storage import Store

from .const import (
    CONF_CHARGER_STATUS_SENSOR,
    CONF_CHARGER_SWITCH,
    CONF_ESS_BATTERY_SENSOR,
    CONF_ESS_POWER_SENSOR,
    CONF_GRID_POWER_SENSOR,
    CONF_GRID_VOLTAGE_SENSOR,
    CONF_WEATHER_ENTITY,
    DOMAIN,
)
from .coordinator import IpaceSmartChargerCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.NUMBER,
    Platform.SWITCH,
    Platform.BUTTON,
    Platform.DATETIME,
]

DASHBOARD_URL_PATH = "ipace-smart-charging"
DASHBOARD_TITLE = "I-PACE"
DASHBOARD_ICON = "mdi:car-electric"


async def _async_setup_auto_dashboard(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Create or update the built-in I-PACE Lovelace dashboard automatically."""
    template_path = Path(__file__).parent / "dashboard_template.yaml"
    if not template_path.exists():
        _LOGGER.warning("Dashboard template not found at %s", template_path)
        return

    raw_yaml = await hass.async_add_executor_job(template_path.read_text, "utf-8")
    cfg = {**entry.data, **entry.options}

    replacements = {
        "switch.schneider_charge_control": cfg.get(CONF_CHARGER_SWITCH) or "switch.schneider_charge_control",
        "sensor.schneider_status_connector": cfg.get(CONF_CHARGER_STATUS_SENSOR) or "sensor.schneider_status_connector",
        "sensor.garage_deye_grid_l1_voltage": cfg.get(CONF_GRID_VOLTAGE_SENSOR) or "sensor.garage_deye_grid_l1_voltage",
        "sensor.garage_deye_grid_power": cfg.get(CONF_GRID_POWER_SENSOR) or "sensor.garage_deye_grid_power",
        "sensor.garage_deye_battery": cfg.get(CONF_ESS_BATTERY_SENSOR) or "sensor.garage_deye_battery",
        "sensor.garage_deye_battery_power": cfg.get(CONF_ESS_POWER_SENSOR) or "sensor.garage_deye_battery_power",
        "weather.golovna": cfg.get(CONF_WEATHER_ENTITY) or "weather.forecast_home",
    }

    for placeholder, real_entity in replacements.items():
        raw_yaml = raw_yaml.replace(placeholder, real_entity)

    dashboard_config: dict[str, Any] = yaml.safe_load(raw_yaml) or {}

    # Register dashboard metadata in Lovelace storage if missing
    dashboards_store = Store(hass, 1, "lovelace_dashboards")
    dashboards_data = await dashboards_store.async_load() or {"items": []}
    items: list[dict[str, Any]] = dashboards_data.setdefault("items", [])

    if not any(item.get("url_path") == DASHBOARD_URL_PATH for item in items):
        items.append(
            {
                "id": DASHBOARD_URL_PATH,
                "url_path": DASHBOARD_URL_PATH,
                "title": DASHBOARD_TITLE,
                "icon": DASHBOARD_ICON,
                "show_in_sidebar": True,
                "require_admin": False,
                "mode": "storage",
            }
        )
        await dashboards_store.async_save(dashboards_data)

    # Save rendered views into Lovelace dashboard storage
    config_store = Store(hass, 1, f"lovelace.{DASHBOARD_URL_PATH}")
    await config_store.async_save({"config": dashboard_config})

    # Register sidebar panel immediately without requiring HA restart
    try:
        lovelace_data = hass.data.get("lovelace")
        if lovelace_data and hasattr(lovelace_data, "dashboards"):
            if DASHBOARD_URL_PATH not in lovelace_data.dashboards:
                lovelace_data.dashboards[DASHBOARD_URL_PATH] = lovelace_dashboard.LovelaceStorage(
                    hass,
                    {
                        "id": DASHBOARD_URL_PATH,
                        "url_path": DASHBOARD_URL_PATH,
                        "title": DASHBOARD_TITLE,
                        "icon": DASHBOARD_ICON,
                        "show_in_sidebar": True,
                        "require_admin": False,
                        "mode": "storage",
                    },
                )
        async_register_built_in_panel(
            hass,
            component_name="lovelace",
            sidebar_title=DASHBOARD_TITLE,
            sidebar_icon=DASHBOARD_ICON,
            frontend_url_path=DASHBOARD_URL_PATH,
            config={"mode": "storage"},
            require_admin=False,
            update=True,
        )
    except Exception as err:  # noqa: BLE001
        _LOGGER.debug("Sidebar panel registration deferred until reload: %s", err)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Jaguar I-PACE Smart Charging from a config entry."""
    coordinator = IpaceSmartChargerCoordinator(hass, entry)
    await coordinator.async_initialize()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    try:
        await _async_setup_auto_dashboard(hass, entry)
    except Exception as err:  # noqa: BLE001
        _LOGGER.warning("Could not auto-create I-PACE dashboard: %s", err)

    # Register helper services for dashboard buttons
    async def handle_shift_weekend_time(call: ServiceCall) -> None:
        minutes = int(call.data.get("minutes", 15))
        await coordinator.async_shift_weekend_time(minutes)

    async def handle_shift_manual_datetime(call: ServiceCall) -> None:
        minutes = int(call.data.get("minutes", 15))
        await coordinator.async_shift_manual_datetime(minutes)

    async def handle_safe_restart_ha(call: ServiceCall) -> None:
        await coordinator.async_safe_restart_ha()

    if not hass.services.has_service(DOMAIN, "shift_weekend_time"):
        hass.services.async_register(
            DOMAIN,
            "shift_weekend_time",
            handle_shift_weekend_time,
            schema=vol.Schema({vol.Required("minutes"): vol.Coerce(int)}),
        )

    if not hass.services.has_service(DOMAIN, "shift_manual_datetime"):
        hass.services.async_register(
            DOMAIN,
            "shift_manual_datetime",
            handle_shift_manual_datetime,
            schema=vol.Schema({vol.Required("minutes"): vol.Coerce(int)}),
        )

    if not hass.services.has_service(DOMAIN, "safe_restart_ha"):
        hass.services.async_register(
            DOMAIN,
            "safe_restart_ha",
            handle_safe_restart_ha,
        )

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Handle options update."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    coordinator: IpaceSmartChargerCoordinator = hass.data[DOMAIN][entry.entry_id]
    await coordinator.async_shutdown()

    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id)
    return unload_ok
