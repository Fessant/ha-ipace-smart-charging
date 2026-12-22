"""Button platform for Jaguar I-PACE Smart Charging."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import IpaceSmartChargerCoordinator


def _device_info(entry: ConfigEntry) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name="I-PACE",
        manufacturer="Jaguar / Community",
        model="I-PACE Smart EVSE Controller",
    )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up button entities."""
    coordinator: IpaceSmartChargerCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            IpaceActionButton(
                coordinator,
                entry,
                key="toggle_charge_delay",
                name="I-PACE Toggle Charge (10s Delay)",
                icon="mdi:ev-station",
                action_fn=coordinator.async_toggle_charge_with_delay,
            ),
            IpaceActionButton(
                coordinator,
                entry,
                key="toggle_climate_delay",
                name="I-PACE Toggle Climate & App",
                icon="mdi:fan",
                action_fn=coordinator.async_toggle_climate_with_delay,
            ),
            IpaceActionButton(
                coordinator,
                entry,
                key="trigger_double_tap_hint",
                name="I-PACE Double Tap Hint",
                icon="mdi:gesture-double-tap",
                action_fn=coordinator.async_trigger_double_tap_hint,
            ),
            IpaceActionButton(
                coordinator,
                entry,
                key="safe_restart_ha",
                name="I-PACE Safe Restart HA",
                icon="mdi:restart-alert",
                action_fn=coordinator.async_safe_restart_ha,
            ),
        ]
    )


class IpaceActionButton(CoordinatorEntity[IpaceSmartChargerCoordinator], ButtonEntity):
    """Action button entity."""

    def __init__(
        self,
        coordinator: IpaceSmartChargerCoordinator,
        entry: ConfigEntry,
        key: str,
        name: str,
        icon: str,
        action_fn,
    ) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_suggested_object_id = f"i_pace_{key}"
        self._attr_has_entity_name = False
        self._attr_name = name
        self._attr_icon = icon
        self._attr_device_info = _device_info(entry)
        self._action_fn = action_fn

    async def async_press(self) -> None:
        await self._action_fn()
