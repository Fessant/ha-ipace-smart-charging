"""Sensor platform for Jaguar I-PACE Smart Charging."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, UnitOfElectricCurrent, UnitOfPower, UnitOfTemperature, UnitOfTime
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
    """Set up sensors."""
    coordinator: IpaceSmartChargerCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            IpaceEstimatedBatterySensor(coordinator, entry),
            IpaceLogicSummarySensor(coordinator, entry),
            IpaceOutageTimelineSensor(coordinator, entry),
            IpaceAvailableGridHoursSensor(coordinator, entry),
            IpaceEstimatedGridCapacitySensor(coordinator, entry),
            IpaceTargetSocSensor(coordinator, entry),
            IpaceNightTargetCurrentSensor(coordinator, entry),
            IpaceWarmupTargetCurrentSensor(coordinator, entry),
            IpaceWarmupDurationSensor(coordinator, entry),
            IpaceWarmupStartTimeSensor(coordinator, entry),
            IpaceForecastMinTempSensor(coordinator, entry),
            IpaceDelayCountdownSensor(coordinator, entry),
            IpaceGridVoltage6hAvgSensor(coordinator, entry),
            IpaceNightCurrentKwTextSensor(coordinator, entry),
            IpaceMaxGridLimitKwTextSensor(coordinator, entry),
            IpaceChargerPowerSensor(coordinator, entry),
            Ipace12vBatteryStatsSensor(coordinator, entry),

        ]
    )


class _BaseIpaceSensor(CoordinatorEntity[IpaceSmartChargerCoordinator], SensorEntity):
    """Base sensor class."""
    _attr_has_entity_name = False
    def __init__(
        self,
        coordinator: IpaceSmartChargerCoordinator,
        entry: ConfigEntry,
        key: str,
        name: str,
    ) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_suggested_object_id = f"i_pace_{key}"
        self._attr_has_entity_name = False
        self._attr_name = name
        self._attr_device_info = _device_info(entry)


class IpaceEstimatedBatterySensor(_BaseIpaceSensor):
    """Live estimated SOC between cloud syncs."""

    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_native_unit_of_measurement = PERCENTAGE

    def __init__(self, coordinator: IpaceSmartChargerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "estimated_battery", "I-PACE Estimated Battery")

    @property
    def native_value(self) -> int:
        return self.coordinator.get_estimated_battery()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        ts = self.coordinator.anchor_updated_at
        mins = int(round((dt_util.now() - ts).total_seconds() / 60)) if ts else 0
        if mins <= 15:
            color = "rgb(34, 197, 94)"
        elif mins <= 25:
            color = "rgb(234, 179, 8)"
        else:
            color = "rgb(239, 68, 68)"
        return {
            "minutes_since_sync": mins,
            "icon_color": color,
        }


class IpaceLogicSummarySensor(_BaseIpaceSensor):
    """Human-readable status and reasoning informer."""

    _attr_icon = "mdi:brain"

    def __init__(self, coordinator: IpaceSmartChargerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "logic_summary", "I-PACE Logic Summary")

    @property
    def native_value(self) -> str:
        primary, _ = self.coordinator.get_logic_summary()
        return primary

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        primary, secondary = self.coordinator.get_logic_summary()
        return {
            "primary": primary,
            "secondary": secondary,
            "warmup_active": self.coordinator.warmup_active,
            "soft_stop_running": self.coordinator.soft_stop_running,
            "double_tap_hint": (
                self.coordinator.double_tap_hint_until is not None
                and dt_util.now() < self.coordinator.double_tap_hint_until
            ),
            "is_day_voltage_mode": self.coordinator.is_day_voltage_mode(),
        }


class IpaceOutageTimelineSensor(_BaseIpaceSensor):
    """24-hour bar string for outage timeline chart."""

    _attr_icon = "mdi:chart-timeline"

    def __init__(self, coordinator: IpaceSmartChargerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "outage_timeline_24h", "I-PACE Outage Timeline 24h")

    @property
    def native_value(self) -> str:
        return self.coordinator.timeline_24h

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"start_hour": self.coordinator.timeline_start_hour}


class IpaceAvailableGridHoursSensor(_BaseIpaceSensor):
    """Available grid hours until 06:30."""

    _attr_native_unit_of_measurement = UnitOfTime.HOURS
    _attr_icon = "mdi:transmission-tower"

    def __init__(self, coordinator: IpaceSmartChargerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "available_grid_hours", "I-PACE Available Grid Hours")

    @property
    def native_value(self) -> float:
        return self.coordinator.available_grid_hours

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"forecast_source": self.coordinator.forecast_source}


class IpaceEstimatedGridCapacitySensor(_BaseIpaceSensor):
    """Self-learning EMA grid capacity in kW."""

    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.KILO_WATT

    def __init__(self, coordinator: IpaceSmartChargerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(
            coordinator, entry, "estimated_grid_capacity", "I-PACE Estimated Grid Capacity"
        )

    @property
    def native_value(self) -> float:
        return float(self.coordinator.settings["estimated_grid_capacity_kw"])


class IpaceTargetSocSensor(_BaseIpaceSensor):
    """Effective target SOC for current day/night."""

    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_icon = "mdi:battery-charging-80"

    def __init__(self, coordinator: IpaceSmartChargerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "target_soc", "I-PACE Target SOC")

    @property
    def native_value(self) -> int:
        return self.coordinator.get_target_soc()


class IpaceNightTargetCurrentSensor(_BaseIpaceSensor):
    """Calculated optimal night current in Amps."""

    _attr_device_class = SensorDeviceClass.CURRENT
    _attr_native_unit_of_measurement = UnitOfElectricCurrent.AMPERE

    def __init__(self, coordinator: IpaceSmartChargerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "night_target_current", "I-PACE Night Target Current")

    @property
    def native_value(self) -> int:
        return self.coordinator.get_night_target_current()


class IpaceWarmupTargetCurrentSensor(_BaseIpaceSensor):
    """Two-stage PTC heater target current in Amps."""

    _attr_device_class = SensorDeviceClass.CURRENT
    _attr_native_unit_of_measurement = UnitOfElectricCurrent.AMPERE

    def __init__(self, coordinator: IpaceSmartChargerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(
            coordinator, entry, "warmup_target_current", "I-PACE Warmup Target Current"
        )

    @property
    def native_value(self) -> int:
        return self.coordinator.get_warmup_target_current()


class IpaceWarmupDurationSensor(_BaseIpaceSensor):
    """Calculated battery preheating duration in minutes."""

    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_icon = "mdi:timer-outline"

    def __init__(self, coordinator: IpaceSmartChargerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "warmup_duration", "I-PACE Warmup Duration")

    @property
    def native_value(self) -> int:
        return self.coordinator.get_warmup_duration()


class IpaceWarmupStartTimeSensor(_BaseIpaceSensor):
    """Calculated battery preheating start time (HH:MM)."""

    _attr_icon = "mdi:clock-start"

    def __init__(self, coordinator: IpaceSmartChargerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(
            coordinator, entry, "warmup_start_time", "I-PACE Warmup Start Time"
        )

    @property
    def native_value(self) -> str:
        end_dt = self.coordinator.get_active_warmup_end()
        dur = self.coordinator.get_warmup_duration()
        return (end_dt - timedelta(minutes=dur)).strftime("%H:%M")


class IpaceForecastMinTempSensor(_BaseIpaceSensor):
    """4-hour minimum forecast temperature."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS

    def __init__(self, coordinator: IpaceSmartChargerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "forecast_min_temp", "I-PACE Forecast Min Temp")

    @property
    def native_value(self) -> float:
        return self.coordinator.forecast_min_temp


class IpaceDelayCountdownSensor(_BaseIpaceSensor):
    """10-second confirmation countdown remaining seconds."""

    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_icon = "mdi:timer-sand"

    def __init__(self, coordinator: IpaceSmartChargerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "delay_countdown", "I-PACE Delay Countdown")

    @property
    def native_value(self) -> int:
        if self.coordinator.delay_end_time is None:
            return 0
        rem = (self.coordinator.delay_end_time - dt_util.now()).total_seconds()
        return max(0, int(round(rem)))


class IpaceGridVoltage6hAvgSensor(_BaseIpaceSensor):
    """6-hour rolling mean grid voltage."""

    _attr_native_unit_of_measurement = "V"
    _attr_icon = "mdi:sine-wave"

    def __init__(self, coordinator: IpaceSmartChargerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "grid_voltage_6h_avg", "I-PACE Grid Voltage 6h Avg")

    @property
    def native_value(self) -> float:
        return self.coordinator.get_6h_avg_voltage()


class IpaceNightCurrentKwTextSensor(_BaseIpaceSensor):
    """Formatted string showing night target current in Amps and kW."""

    _attr_icon = "mdi:current-ac"

    def __init__(self, coordinator: IpaceSmartChargerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(
            coordinator, entry, "night_current_kw_text", "I-PACE Night Current kW Text"
        )

    @property
    def native_value(self) -> str:
        amps = self.coordinator.get_night_target_current()
        volt = self.coordinator._get_float(self.coordinator.cfg.get("grid_voltage_sensor"), 220.0) or 220.0
        kw = round((amps * volt) / 1000.0, 2)
        return f"{amps} A / {kw} kW"


class IpaceMaxGridLimitKwTextSensor(_BaseIpaceSensor):
    """Formatted string showing max grid current limit in Amps and kW."""

    _attr_icon = "mdi:speedometer"

    def __init__(self, coordinator: IpaceSmartChargerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(
            coordinator, entry, "max_grid_limit_kw_text", "I-PACE Max Grid Limit kW Text"
        )

    @property
    def native_value(self) -> str:
        amps = int(self.coordinator.settings["max_grid_current"])
        volt = self.coordinator._get_float(self.coordinator.cfg.get("grid_voltage_sensor"), 220.0) or 220.0
        kw = round((amps * volt) / 1000.0, 2)
        return f"{amps} A / {kw} kW"

class IpaceChargerPowerSensor(_BaseIpaceSensor):
    """Realtime EV charger power in kW."""

    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.KILO_WATT
    _attr_icon = "mdi:ev-plug-type2"

    def __init__(self, coordinator: IpaceSmartChargerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "charger_power", "I-PACE Charger Power")

    @property
    def native_value(self) -> float:
        return self.coordinator.get_charger_realtime_power_kw()


class Ipace12vBatteryStatsSensor(_BaseIpaceSensor):
    """12V auxiliary battery voltage with 7-day min, idle avg, and DC-DC avg."""

    _attr_device_class = SensorDeviceClass.VOLTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "V"
    _attr_icon = "mdi:car-battery"

    def __init__(self, coordinator: IpaceSmartChargerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "12v_battery_stats", "I-PACE 12V Battery Stats")

    @property
    def native_value(self) -> float | None:
        return self.coordinator.v12_current

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "min_7d": self.coordinator.get_12v_min_7d(),
            "idle_avg": self.coordinator.v12_idle_avg,
            "dcdc_avg": self.coordinator.v12_dcdc_avg,
        }
