"""Switch platform for Jaguar I-PACE Smart Charging."""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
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
    """Set up switch entities."""
    coordinator: IpaceSmartChargerCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            IpaceSettingSwitch(
                coordinator,
                entry,
                key="night_tariff_enabled",
                name="I-PACE Night Tariff Enabled",
                icon="mdi:weather-night",
            ),
            IpaceSettingSwitch(
                coordinator,
                entry,
                key="weekend_auto_enabled",
                name="I-PACE Weekend Auto Preheat",
                icon="mdi:calendar-weekend",
            ),
            IpaceSettingSwitch(
                coordinator,
                entry,
                key="manual_schedule_enabled",
                name="I-PACE Manual Schedule Enabled",
                icon="mdi:calendar-clock",
            ),
            IpaceSettingSwitch(
                coordinator,
                entry,
                key="show_schedule_panel",
                name="I-PACE Show Schedule Panel",
                icon="mdi:calendar-clock",
            ),
        ]
    )


class IpaceSettingSwitch(CoordinatorEntity[IpaceSmartChargerCoordinator], SwitchEntity):
    """Persistent boolean switch."""

    def __init__(
        self,
        coordinator: IpaceSmartChargerCoordinator,
        entry: ConfigEntry,
        key: str,
        name: str,
        icon: str,
    ) -> None:
        super().__init__(coordinator)
        self._key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_suggested_object_id = f"i_pace_{key}"
        self._attr_name = name
        self._attr_icon = icon
        self._attr_device_info = _device_info(entry)

    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.settings[self._key])

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.coordinator.settings[self._key] = True
        await self.coordinator.async_save_settings()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.coordinator.settings[self._key] = False
        await self.coordinator.async_save_settings()
