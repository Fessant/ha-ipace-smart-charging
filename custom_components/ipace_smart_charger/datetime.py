"""DateTime platform for Jaguar I-PACE Smart Charging."""
from __future__ import annotations

from datetime import datetime

from homeassistant.components.datetime import DateTimeEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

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
    """Set up datetime entities."""
    coordinator: IpaceSmartChargerCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([IpaceManualEndDateTime(coordinator, entry)])


class IpaceManualEndDateTime(CoordinatorEntity[IpaceSmartChargerCoordinator], DateTimeEntity):
    """Manual departure date & time entity."""

    _attr_icon = "mdi:calendar-clock"

    def __init__(self, coordinator: IpaceSmartChargerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_manual_end_datetime"
        self._attr_suggested_object_id = "i_pace_manual_departure_datetime"
        self._attr_has_entity_name = False
        self._attr_name = "I-PACE Manual Departure DateTime"
        self._attr_suggested_object_id = "i_pace_grid_voltage_min"
        self._attr_device_info = _device_info(entry)

    @property
    def native_value(self) -> datetime | None:
        raw = self.coordinator.settings.get("manual_end_datetime")
        if not raw:
            return None
        parsed = dt_util.parse_datetime(raw)
        return dt_util.as_local(parsed) if parsed else None

    async def async_set_value(self, value: datetime) -> None:
        self.coordinator.settings["manual_end_datetime"] = dt_util.as_local(value).isoformat()
        await self.coordinator.async_save_settings()
