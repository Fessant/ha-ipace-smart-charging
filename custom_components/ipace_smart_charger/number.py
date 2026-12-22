"""Number platform for Jaguar I-PACE Smart Charging."""
from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, UnitOfElectricCurrent, UnitOfElectricPotential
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
    """Set up number entities."""
    coordinator: IpaceSmartChargerCoordinator = hass.data[DOMAIN][entry.entry_id]
    entities: list[NumberEntity] = [
        IpaceSettingNumber(
            coordinator,
            entry,
            key="max_grid_current",
            name="I-PACE Max Grid Current",
            icon="mdi:current-ac",
            min_val=6,
            max_val=32,
            step=1,
            unit=UnitOfElectricCurrent.AMPERE,
        ),
        IpaceActiveMinVoltageNumber(coordinator, entry),
        IpaceSettingNumber(
            coordinator,
            entry,
            key="voltage_hysteresis",
            name="I-PACE Grid Voltage Hysteresis",
            icon="mdi:arrow-expand-horizontal",
            min_val=2,
            max_val=15,
            step=1,
            unit=UnitOfElectricPotential.VOLT,
        ),
        IpaceSettingNumber(
            coordinator,
            entry,
            key="global_max_soc",
            name="I-PACE Global Max SOC",
            icon="mdi:shield-lock",
            min_val=70,
            max_val=100,
            step=1,
            unit=PERCENTAGE,
        ),
        IpaceSettingNumber(
            coordinator,
            entry,
            key="weekday_target_soc",
            name="I-PACE Weekday Target SOC",
            icon="mdi:battery-60",
            min_val=40,
            max_val=90,
            step=5,
            unit=PERCENTAGE,
        ),
        IpaceSettingNumber(
            coordinator,
            entry,
            key="weekend_target_soc",
            name="I-PACE Weekend Target SOC",
            icon="mdi:battery-80",
            min_val=50,
            max_val=95,
            step=5,
            unit=PERCENTAGE,
        ),
        IpaceSettingNumber(
            coordinator,
            entry,
            key="ess_min_soc_blackout",
            name="I-PACE ESS Min SOC Blackout",
            icon="mdi:home-battery-outline",
            min_val=20,
            max_val=90,
            step=5,
            unit=PERCENTAGE,
        ),
        IpaceSettingNumber(
            coordinator,
            entry,
            key="strong_grid_voltage",
            name="I-PACE Strong Grid Voltage Threshold",
            icon="mdi:transmission-tower-export",
            min_val=205,
            max_val=235,
            step=1,
            unit=UnitOfElectricPotential.VOLT,
        ),
        IpaceSettingNumber(
            coordinator,
            entry,
            key="warmup_boost_current",
            name="I-PACE Warmup Boost Current",
            icon="mdi:fire",
            min_val=10,
            max_val=32,
            step=1,
            unit=UnitOfElectricCurrent.AMPERE,
        ),
    ]
    async_add_entities(entities)


class IpaceSettingNumber(CoordinatorEntity[IpaceSmartChargerCoordinator], NumberEntity):
    """Generic persistent setting number."""

    _attr_mode = NumberMode.BOX

    def __init__(
        self,
        coordinator: IpaceSmartChargerCoordinator,
        entry: ConfigEntry,
        key: str,
        name: str,
        icon: str,
        min_val: float,
        max_val: float,
        step: float,
        unit: str,
    ) -> None:
        super().__init__(coordinator)
        self._key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_suggested_object_id = f"i_pace_{key}"
        self._attr_has_entity_name = False
        self._attr_name = name
        self._attr_icon = icon
        self._attr_native_min_value = min_val
        self._attr_native_max_value = max_val
        self._attr_native_step = step
        self._attr_native_unit_of_measurement = unit
        self._attr_device_info = _device_info(entry)

    @property
    def native_value(self) -> float:
        return float(self.coordinator.settings[self._key])

    async def async_set_native_value(self, value: float) -> None:
        self.coordinator.settings[self._key] = int(round(value))
        await self.coordinator.async_save_settings()


class IpaceActiveMinVoltageNumber(CoordinatorEntity[IpaceSmartChargerCoordinator], NumberEntity):
    """Minimum grid voltage threshold with automatic Day (10-18) / Night (18-10) memory."""

    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 185
    _attr_native_max_value = 230
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfElectricPotential.VOLT

    def __init__(self, coordinator: IpaceSmartChargerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_grid_voltage_min"
        self._attr_has_entity_name = False
        self._attr_name = "I-PACE Grid Voltage Min"
        self._attr_device_info = _device_info(entry)

    @property
    def icon(self) -> str:
        return "mdi:weather-sunny" if self.coordinator.is_day_voltage_mode() else "mdi:weather-night"

    @property
    def native_value(self) -> float:
        return float(self.coordinator.get_active_min_voltage())

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_active_min_voltage(value)