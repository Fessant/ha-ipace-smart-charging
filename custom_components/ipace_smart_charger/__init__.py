"""The Jaguar I-PACE Smart Charging integration."""
from __future__ import annotations

import logging
import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN
from .coordinator import IpaceSmartChargerCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.NUMBER,
    Platform.SWITCH,
    Platform.BUTTON,
    Platform.DATETIME,
]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Jaguar I-PACE Smart Charging from a config entry."""
    coordinator = IpaceSmartChargerCoordinator(hass, entry)
    await coordinator.async_initialize()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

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
