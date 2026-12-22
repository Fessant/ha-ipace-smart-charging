"""Core logic and coordinator for Jaguar I-PACE Smart Charging."""
from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime, time, timedelta
import logging
import math
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import (
    CONF_CAR_BATTERY_SENSOR,
    CONF_CAR_12V_VOLTAGE_SENSOR,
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
    DEFAULT_ESS_MIN_SOC,
    DEFAULT_GLOBAL_MAX_SOC,
    DEFAULT_MAX_CURRENT,
    DEFAULT_MIN_VOLTAGE_DAY,
    DEFAULT_MIN_VOLTAGE_NIGHT,
    DEFAULT_STRONG_GRID_VOLTAGE,
    DEFAULT_VOLTAGE_HYSTERESIS,
    DEFAULT_WARMUP_BOOST_CURRENT,
    DEFAULT_WEEKDAY_TARGET_SOC,
    DEFAULT_WEEKEND_END_TIME,
    DEFAULT_WEEKEND_TARGET_SOC,
    DOMAIN,
    IPACE_APP_PACKAGE,
    IPACE_CHARGING_EFFICIENCY,
    IPACE_EFFECTIVE_KWH_PER_PCT,
    IPACE_USABLE_BATTERY_KWH,
    VALID_PLUGGED_STATES,
)

_LOGGER = logging.getLogger(__name__)
STORAGE_VERSION = 1


class IpaceSmartChargerCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinator managing all Jaguar I-PACE charging & preheating logic."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=5),
        )
        self.entry = entry
        self.cfg = {**entry.data, **entry.options}
        self._store = Store(hass, STORAGE_VERSION, f"{DOMAIN}_{entry.entry_id}")

        # Persistent user settings & state
        self.settings: dict[str, Any] = {
            "max_grid_current": DEFAULT_MAX_CURRENT,
            "min_voltage_day": DEFAULT_MIN_VOLTAGE_DAY,
            "min_voltage_night": DEFAULT_MIN_VOLTAGE_NIGHT,
            "voltage_hysteresis": DEFAULT_VOLTAGE_HYSTERESIS,
            "global_max_soc": DEFAULT_GLOBAL_MAX_SOC,
            "weekday_target_soc": DEFAULT_WEEKDAY_TARGET_SOC,
            "weekend_target_soc": DEFAULT_WEEKEND_TARGET_SOC,
            "ess_min_soc_blackout": DEFAULT_ESS_MIN_SOC,
            "strong_grid_voltage": DEFAULT_STRONG_GRID_VOLTAGE,
            "warmup_boost_current": DEFAULT_WARMUP_BOOST_CURRENT,
            "night_tariff_enabled": True,
            "weekend_auto_enabled": True,
            "manual_schedule_enabled": False,
            "weekend_end_time": DEFAULT_WEEKEND_END_TIME,
            "manual_end_datetime": None,
            "estimated_grid_capacity_kw": 4.5,
            "show_schedule_panel": False
        }

        # Runtime state
        self.warmup_active: bool = False
        self.warmup_started_at: datetime | None = None
        self.climate_started_socket: bool = False
        self.last_charge_ended: datetime | None = None
        self.soft_stop_running: bool = False
        self.delay_end_time: datetime | None = None
        self.double_tap_hint_until: datetime | None = None

        # Telemetry anchor for live SOC estimation
        self.anchor_soc: float | None = None
        self.anchor_updated_at: datetime | None = None
        self.anchor_kwh: float = 0.0

        # Rolling 6h voltage history (timestamp, voltage)
        self._voltage_history: deque[tuple[datetime, float]] = deque(maxlen=4320)
        # 12V battery tracking (7-day rolling min, idle avg, DC-DC avg)
        self._v12_history: deque[tuple[datetime, float]] = deque(maxlen=10080)
        self.v12_current: float | None = None
        self.v12_idle_avg: float | None = None
        self.v12_dcdc_avg: float | None = None

        # Cached external data
        self.forecast_min_temp: float = 0.0
        self.available_grid_hours: float = 6.5
        self.forecast_source: str = "Базова ніч"
        self.timeline_24h: str = "1" * 24
        self.timeline_start_hour: int = dt_util.now().hour

        # Internal timers/listeners
        self._unsubs: list[CALLBACK_TYPE] = []
        self._soft_stop_task: asyncio.Task | None = None
        self._last_ramp_up: datetime = datetime.min.replace(tzinfo=dt_util.UTC)
        self._last_ramp_down: datetime = datetime.min.replace(tzinfo=dt_util.UTC)
        self._last_ema_update: datetime = datetime.min.replace(tzinfo=dt_util.UTC)
        self._last_weather_update: datetime = datetime.min.replace(tzinfo=dt_util.UTC)
        self._last_calendar_update: datetime = datetime.min.replace(tzinfo=dt_util.UTC)
        self._last_auto_start_check: datetime = datetime.min.replace(tzinfo=dt_util.UTC)
        self._weekday_reminded_date: str | None = None
        self._raw_unavailable_since: datetime | None = None

    async def async_initialize(self) -> None:
        """Load persisted settings, set initial anchors, and start listeners."""
        saved = await self._store.async_load()
        if isinstance(saved, dict):
            self.settings.update(saved)

        if not self.settings.get("manual_end_datetime"):
            default_dt = dt_util.now().replace(hour=14, minute=0, second=0, microsecond=0)
            if default_dt < dt_util.now():
                default_dt += timedelta(days=1)
            self.settings["manual_end_datetime"] = default_dt.isoformat()

        # Initialize telemetry anchor from current car SOC
        self._sync_telemetry_anchor()

        # Subscribe to car battery changes
        car_sensor = self.cfg.get(CONF_CAR_BATTERY_SENSOR)
        if car_sensor:
            self._unsubs.append(
                async_track_state_change_event(
                    self.hass, [car_sensor], self._on_car_battery_changed
                )
            )
        v12_sensor = self.cfg.get(CONF_CAR_12V_VOLTAGE_SENSOR)
        if v12_sensor:
            self._update_12v_stats()
            self._unsubs.append(
                async_track_state_change_event(
                    self.hass, [v12_sensor], self._on_12v_battery_changed
                )
            )


        # Subscribe to charger switch changes
        charger_sw = self.cfg.get(CONF_CHARGER_SWITCH)
        if charger_sw:
            self._unsubs.append(
                async_track_state_change_event(
                    self.hass, [charger_sw], self._on_charger_switch_changed
                )
            )

        # Subscribe to connector disconnect
        conn_sensor = self.cfg.get(CONF_CHARGER_STATUS_SENSOR)
        if conn_sensor:
            self._unsubs.append(
                async_track_state_change_event(
                    self.hass, [conn_sensor], self._on_connector_changed
                )
            )

        # Subscribe to calendar updates
        cal_entity = self.cfg.get(CONF_OUTAGES_CALENDAR)
        if cal_entity:
            self._unsubs.append(
                async_track_state_change_event(
                    self.hass, [cal_entity], self._on_calendar_changed
                )
            )

        # 1-second fast tick for countdowns, voltage guard & ramp control
        self._unsubs.append(
            async_track_time_interval(self.hass, self._async_fast_tick, timedelta(seconds=1))
        )

        await self._async_update_weather()
        await self._async_update_calendar()
        await self.async_config_entry_first_refresh()

    async def async_shutdown(self) -> None:
        """Clean up listeners and tasks."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._soft_stop_task and not self._soft_stop_task.done():
            self._soft_stop_task.cancel()

    async def async_save_settings(self) -> None:
        """Persist settings to storage."""
        await self._store.async_save(self.settings)
        self.async_set_updated_data(self._build_state_snapshot())

    # ------------------------------------------------------------------
    # Event callbacks
    # ------------------------------------------------------------------
    @callback
    def _on_car_battery_changed(self, event: Event) -> None:
        """Update telemetry anchor when JLR reports new SOC."""
        self._sync_telemetry_anchor()

    def _on_12v_battery_changed(self, event: Event) -> None:
        """Update 12V battery statistics when new reading arrives."""
        self._update_12v_stats()

    def _update_12v_stats(self) -> None:
        """Calculate current, 7-day min, idle EMA, and DC-DC EMA for 12V battery."""
        v = self._get_float(self.cfg.get(CONF_CAR_12V_VOLTAGE_SENSOR))
        if v is None or not (8.0 < v < 20.0):
            return
        now = dt_util.now()
        self.v12_current = round(v, 1)
        self._v12_history.append((now, v))
        cutoff = now - timedelta(days=7)
        while self._v12_history and self._v12_history[0][0] < cutoff:
            self._v12_history.popleft()

        if v <= 15.2:
            self.v12_idle_avg = round(
                (self.v12_idle_avg * 0.7 + v * 0.3) if self.v12_idle_avg is not None else v,
                1,
            )
        else:
            self.v12_dcdc_avg = round(
                (self.v12_dcdc_avg * 0.7 + v * 0.3) if self.v12_dcdc_avg is not None else v,
                1,
            )

    def _sync_telemetry_anchor(self) -> None:
        """Capture baseline SOC, ignoring 0/unavailable glitches and drops while plugged in."""
        raw_soc = self._get_float(self.cfg.get(CONF_CAR_BATTERY_SENSOR))
        if raw_soc is None or raw_soc <= 0:
            return

        conn_status = self._get_str(self.cfg.get(CONF_CHARGER_STATUS_SENSOR), "Available")
        is_plugged = conn_status in VALID_PLUGGED_STATES
        current_est = self.get_estimated_battery() if self.anchor_soc is not None else None

        # Ignore sudden drops (>3%) while cable remains connected
        if is_plugged and current_est is not None and raw_soc < (current_est - 3):
            _LOGGER.warning(
                "Ignoring suspicious SOC drop from %s%% to %s%% while cable is connected",
                current_est,
                raw_soc,
            )
            return

        self.anchor_soc = raw_soc
        self.anchor_updated_at = dt_util.now()
        energy = self._get_float(self.cfg.get(CONF_CHARGER_ENERGY_SENSOR), 0.0)
        self.anchor_kwh = energy if energy is not None else 0.0


    @callback
    def _on_charger_switch_changed(self, event: Event) -> None:
        """Handle real transitions of charger switch (ignoring HA restart)."""
        old_state = event.data.get("old_state")
        new_state = event.data.get("new_state")
        if not old_state or not new_state:
            return
        if old_state.state == "off" and new_state.state == "on":
            self.hass.async_create_task(self._set_charger_current(6))
        elif old_state.state == "on" and new_state.state == "off":
            self.last_charge_ended = dt_util.now()
            self.climate_started_socket = False
            if self.warmup_active:
                self.warmup_active = False
                self.warmup_started_at = None
            self.hass.async_create_task(self._set_charger_current(6))

    @callback
    def _on_connector_changed(self, event: Event) -> None:
        """Cancel warmup and reset telemetry anchor when cable is unplugged."""
        new_state = event.data.get("new_state")
        if new_state and new_state.state == "Available":
            if self.warmup_active:
                self.warmup_active = False
                self.warmup_started_at = None
            self.climate_started_socket = False
            self.delay_end_time = None
            self._sync_telemetry_anchor()

    @callback
    def _on_calendar_changed(self, event: Event) -> None:
        """Refresh outages schedule when calendar entity updates."""
        self.hass.async_create_task(self._async_update_calendar())

    # ------------------------------------------------------------------
    # Periodic ticks & control loop
    # ------------------------------------------------------------------
    async def _async_fast_tick(self, now: datetime) -> None:
        """1-second loop handling timers, voltage guard, and ramp logic."""
        now_local = dt_util.as_local(now)
        need_ui_push = False

        # 1. Record voltage sample for 6h rolling average
        volt = self._get_float(self.cfg.get(CONF_GRID_VOLTAGE_SENSOR))
        if volt is not None and 100.0 <= volt <= 280.0:
            self._voltage_history.append((now, volt))
            cutoff = now - timedelta(hours=6)
            while self._voltage_history and self._voltage_history[0][0] < cutoff:
                self._voltage_history.popleft()

        # 2. Check 10-second confirmation timer
        if self.delay_end_time is not None:
            need_ui_push = True
            if now >= self.delay_end_time:
                self.delay_end_time = None
                await self._execute_delayed_toggle()

        # 3. Check 3-second double-tap hint expiry
        if self.double_tap_hint_until is not None and now >= self.double_tap_hint_until:
            self.double_tap_hint_until = None
            need_ui_push = True

        # 4. Update EMA grid capacity every 2 minutes
        if (now - self._last_ema_update).total_seconds() >= 120:
            self._last_ema_update = now
            await self._update_ema_grid_capacity()

        # 5. Update weather every 30 minutes & calendar every 10 minutes
        if (now - self._last_weather_update).total_seconds() >= 1800:
            self._last_weather_update = now
            await self._async_update_weather()

        if (now - self._last_calendar_update).total_seconds() >= 600:
            self._last_calendar_update = now
            await self._async_update_calendar()

        # 6. Run main control & protection rules
        await self._async_run_control_rules(now_local)

        if need_ui_push:
            self.async_set_updated_data(self._build_state_snapshot())

    async def _async_update_data(self) -> dict[str, Any]:
        """5-second DataUpdateCoordinator refresh."""
        return self._build_state_snapshot()

    async def _async_run_control_rules(self, now_local: datetime) -> None:
        """Execute all charging, preheating, and grid safety rules."""
        charging = self._is_charger_on()
        conn_status = self._get_str(self.cfg.get(CONF_CHARGER_STATUS_SENSOR), "Available")
        is_plugged = conn_status in VALID_PLUGGED_STATES
        cur_amp = int(self._get_float(self.cfg.get(CONF_CHARGER_CURRENT_NUMBER), 6))
        volt = self._get_float(self.cfg.get(CONF_GRID_VOLTAGE_SENSOR), 225.0)
        grid_kw = self._get_float(self.cfg.get(CONF_GRID_POWER_SENSOR))
        ess_soc = self._get_float(self.cfg.get(CONF_ESS_BATTERY_SENSOR))

        est_soc = self.get_estimated_battery()
        raw_soc = self._get_float(self.cfg.get(CONF_CAR_BATTERY_SENSOR))
        target_soc = self.get_target_soc(now_local)
        global_max = int(self.settings["global_max_soc"])

        # Track raw car sensor unavailability (15 min failsafe)
        if raw_soc is None:
            if self._raw_unavailable_since is None:
                self._raw_unavailable_since = now_local
        else:
            self._raw_unavailable_since = None

        raw_unavail_15m = (
            self._raw_unavailable_since is not None
            and (now_local - self._raw_unavailable_since).total_seconds() >= 900
        )

        # Rule 00: Unconditional Global Hard Cutoff
        if charging and not self.soft_stop_running:
            if est_soc >= global_max or (raw_soc is not None and raw_soc >= global_max):
                self.warmup_active = False
                self.warmup_started_at = None
                await self.async_soft_stop()
                return

        # Rule 0: Dynamic SOC Limit (Night 100% target / Morning 06:30-10:00 catchup to -10%) + failsafe
        mins = now_local.hour * 60 + now_local.minute
        is_morning_catchup = 390 <= mins < 600
        if charging and not self.warmup_active and not self.soft_stop_running:
            if self.settings["night_tariff_enabled"] and is_morning_catchup:
                effective_limit = target_soc - 9
            else:
                effective_limit = target_soc
            if est_soc >= effective_limit or raw_unavail_15m:
                await self.async_soft_stop()
                return

        # Rule 11: Stop night charging at 06:30 if shortfall <= 15%
        if (
            charging
            and self.settings["night_tariff_enabled"]
            and not self.warmup_active
            and not self.soft_stop_running
            and now_local.hour == 6
            and now_local.minute == 30
            and now_local.second < 5
        ):
            if (target_soc - est_soc) <= 15:
                await self.async_soft_stop()
                return

        # Rule 12: Blackout ESS Battery Saver (if grid power sensor is configured and < 0.1 kW)
        if charging and grid_kw is not None and grid_kw < 0.1 and not self.soft_stop_running:
            min_ess = float(self.settings["ess_min_soc_blackout"])
            if ess_soc is not None and ess_soc <= min_ess:
                await self.async_soft_stop()
                return
            if cur_amp > 6:
                await self._set_charger_current(6)
            return

        # Rule 7: Adaptive Voltage Throttle Down (every 15s)
        min_v = self.get_active_min_voltage(now_local)
        if (
            charging
            and cur_amp > 6
            and volt is not None
            and volt < min_v
            and (now_local - self._last_ramp_down).total_seconds() >= 15
        ):
            self._last_ramp_down = now_local
            step = 5 if volt < (min_v - 5) else 1
            await self._set_charger_current(max(6, cur_amp - step))
            return

        # Rule 6 & 14: Smooth Ramp Down to Warmup or Night Target Cap (every 15-20s)
        is_night_window = mins >= 1410 or mins < 390
        if charging and not self.soft_stop_running:
            if (
                self.warmup_active
                and (now_local - self._last_ramp_down).total_seconds() >= 15
            ):
                w_cap = self.get_warmup_target_current(now_local)
                if cur_amp > w_cap:
                    self._last_ramp_down = now_local
                    await self._set_charger_current(max(w_cap, cur_amp - 1))
                    return
            elif (
                self.settings["night_tariff_enabled"]
                and not self.warmup_active
                and is_night_window
                and (now_local - self._last_ramp_down).total_seconds() >= 20
            ):
                n_cap = self.get_night_target_current(now_local)
                if cur_amp > n_cap:
                    self._last_ramp_down = now_local
                    await self._set_charger_current(max(n_cap, cur_amp - 1))
                    return

        # Rule 8: Smooth Ramp Up on Stable Voltage (every 20s)
        hyst = float(self.settings["voltage_hysteresis"])
        grid_ok = grid_kw is None or grid_kw > 0.15
        if (
            charging
            and not self.soft_stop_running
            and grid_ok
            and volt is not None
            and volt > (min_v + hyst)
            and (now_local - self._last_ramp_up).total_seconds() >= 20
        ):
            if self.warmup_active:
                cap = self.get_warmup_target_current(now_local)
            elif self.settings["night_tariff_enabled"] and is_night_window:
                cap = self.get_night_target_current(now_local)
            else:
                cap = int(self.settings["max_grid_current"])

            if cur_amp < cap:
                self._last_ramp_up = now_local
                await self._set_charger_current(min(cap, cur_amp + 1))

        # Scheduled & Manual Preheating Rules (Rules 1, 3, 4, 5, 15)
        await self._async_run_preheat_rules(now_local, charging, is_plugged, est_soc, target_soc, global_max)

        # Auto-Start & Grid-Restore Rules (Rules 10 & 13, checked every 5s)
        if (
            not charging
            and is_plugged
            and not self.soft_stop_running
            and self.delay_end_time is None
            and grid_ok
            and (now_local - self._last_auto_start_check).total_seconds() >= 5
        ):
            self._last_auto_start_check = now_local
            await self._async_check_auto_start(now_local, est_soc, target_soc, is_night_window, is_morning_catchup)

    async def _async_run_preheat_rules(
        self,
        now_local: datetime,
        charging: bool,
        is_plugged: bool,
        est_soc: int,
        target_soc: int,
        global_max: int,
    ) -> None:
        """Handle weekday reminders, scheduled battery/cabin preheat, and stop conditions."""
        dur = self.get_warmup_duration()
        end_dt = self.get_active_warmup_end(now_local)
        warmup_start = end_dt - timedelta(minutes=dur)
        cabin_start = end_dt - timedelta(minutes=25)

        is_weekend = now_local.weekday() in (5, 6)
        is_scheduled = bool(self.settings["manual_schedule_enabled"]) or (
            is_weekend and bool(self.settings["weekend_auto_enabled"])
        )

        # Rule 1: Weekday 14:00 reminder
        if (
            not is_weekend
            and not self.settings["manual_schedule_enabled"]
            and dur > 0
            and is_plugged
        ):
            target_14 = now_local.replace(hour=14, minute=0, second=0, microsecond=0)
            remind_dt = target_14 - timedelta(minutes=(dur + 30))
            today_str = now_local.strftime("%Y-%m-%d")
            if (
                self._weekday_reminded_date != today_str
                and remind_dt <= now_local < (remind_dt + timedelta(minutes=2))
            ):
                self._weekday_reminded_date = today_str
                await self._send_mobile_notification(
                    title="Jaguar I-PACE: Прогрів на 14:00?",
                    message=f"Прогноз до {self.forecast_min_temp}°C. Прогрів батареї займе {dur} хв (старт о {warmup_start.strftime('%H:%M')}).",
                )

        # Rule 3: Battery preheat start
        if (
            is_scheduled
            and is_plugged
            and not self.warmup_active
            and dur > 0
            and est_soc < global_max
            and warmup_start <= now_local < end_dt
        ):
            self.warmup_active = True
            self.warmup_started_at = now_local
            if not charging:
                self.climate_started_socket = True
                await self._set_charger_current(6)
                await self._set_charger_switch(True)

        # Rule 4: Cabin preconditioning start (25 min before departure)
        air_t = self._get_weather_temp()
        if (
            is_scheduled
            and is_plugged
            and est_soc > 30
            and est_soc < global_max
            and air_t < 10.0
            and cabin_start <= now_local < (cabin_start + timedelta(minutes=1))
        ):
            if not charging:
                self.warmup_active = True
                self.warmup_started_at = now_local
                self.climate_started_socket = True
                await self._set_charger_current(6)
                await self._set_charger_switch(True)
            await self._send_mobile_notification(
                title="Jaguar I-PACE: Час гріти салон",
                message="Станція подала живлення від мережі. Увімкніть клімат у додатку Jaguar Remote — виїзд через 25 хв.",
            )

        # Rule 5 & 15: Stop preheating
        if self.warmup_active:
            warmup_cap = min(global_max, target_soc + 10) if is_scheduled else global_max
            time_up = is_scheduled and now_local >= end_dt
            manual_timeout = (
                not is_scheduled
                and self.warmup_started_at is not None
                and (now_local - self.warmup_started_at).total_seconds() >= 2100  # 35 min
            )
            if time_up or manual_timeout or est_soc >= warmup_cap:
                self.warmup_active = False
                self.warmup_started_at = None
                if self.settings["manual_schedule_enabled"]:
                    self.settings["manual_schedule_enabled"] = False
                    await self.async_save_settings()
                if self.climate_started_socket:
                    self.climate_started_socket = False
                    if charging:
                        await self.async_soft_stop()

    async def _async_check_auto_start(
        self,
        now_local: datetime,
        est_soc: int,
        target_soc: int,
        is_night_window: bool,
        is_morning_catchup: bool,
    ) -> None:
        """Rule 10 & 13: Smart proportional night start & grid restore resume."""
        needed = target_soc - est_soc
        if needed <= 0:
            return

        # Warmup resume after grid restoration
        if self.warmup_active:
            await self._set_charger_current(6)
            await self._set_charger_switch(True)
            return

        if not self.settings["night_tariff_enabled"]:
            return

        # Rule 13: Morning catchup resume (06:30 - 10:00 if shortfall > 15%)
        if is_morning_catchup and needed > 15:
            await self._set_charger_current(6)
            await self._set_charger_switch(True)
            return

        # Rule 10: Proportional early shift from 23:30 + strong grid 01:00 delay
        grid_cap_kw = max(1.3, float(self.settings["estimated_grid_capacity_kw"]))
        night_window_h = min(self.available_grid_hours, 7.0)
        possible_pct = round((night_window_h * grid_cap_kw) / IPACE_EFFECTIVE_KWH_PER_PCT, 1)
        shortfall = max(0.0, needed - possible_pct)

        avg_v = self.get_6h_avg_voltage()
        strong_v = float(self.settings["strong_grid_voltage"])
        mins = now_local.hour * 60 + now_local.minute

        if shortfall >= 10.0:
            extra_steps = int((shortfall - 10.0) // 5) + 1
            early_start_min = max(1080, 1410 - (extra_steps * 60))
            is_time_ok = (mins >= early_start_min) or (mins < 390)
        elif (
            shortfall == 0.0
            and avg_v > strong_v
            and needed <= 25
            and self.available_grid_hours > 4.5
        ):
            is_time_ok = 60 <= mins < 390
        else:
            is_time_ok = is_night_window

        if is_time_ok:
            await self._set_charger_current(6)
            await self._set_charger_switch(True)

    # ------------------------------------------------------------------
    # User actions (Buttons, Services, Soft-Stop)
    # ------------------------------------------------------------------
    async def async_trigger_double_tap_hint(self) -> None:
        """Show 'Double tap' hint on buttons for 3 seconds."""
        self.double_tap_hint_until = dt_util.now() + timedelta(seconds=3)
        self.async_set_updated_data(self._build_state_snapshot())

    async def async_toggle_charge_with_delay(self) -> None:
        """Toggle 10-second confirmation timer for manual charge start/stop."""
        self.double_tap_hint_until = None
        if self.delay_end_time is not None:
            self.delay_end_time = None
        else:
            self.delay_end_time = dt_util.now() + timedelta(seconds=10)
        self.async_set_updated_data(self._build_state_snapshot())

    async def async_toggle_climate_with_delay(self) -> None:
        """Start/stop manual preheating with 10s delay & launch Jaguar Remote."""
        self.double_tap_hint_until = None
        if self.warmup_active:
            if self.delay_end_time is not None:
                self.delay_end_time = None
            self.warmup_active = False
            self.warmup_started_at = None
            if self.climate_started_socket:
                self.climate_started_socket = False
                if self._is_charger_on():
                    await self.async_soft_stop()
            self.async_set_updated_data(self._build_state_snapshot())
            return

        # Start preheat
        conn_status = self._get_str(self.cfg.get(CONF_CHARGER_STATUS_SENSOR), "Available")
        if conn_status in VALID_PLUGGED_STATES:
            self.warmup_active = True
            self.warmup_started_at = dt_util.now()
            if not self._is_charger_on() and self.delay_end_time is None:
                self.climate_started_socket = True
                self.delay_end_time = dt_util.now() + timedelta(seconds=10)
            else:
                self.climate_started_socket = False

        # Launch Jaguar Remote on user's phone
        await self._send_launch_app_command()
        self.async_set_updated_data(self._build_state_snapshot())

    async def _execute_delayed_toggle(self) -> None:
        """Execute start or soft-stop after 10-second countdown finishes."""
        if not self._is_charger_on():
            await self._set_charger_current(6)
            await self._set_charger_switch(True)
        else:
            await self.async_soft_stop()

    async def async_soft_stop(self) -> None:
        """Gradually step down current (-1 A per 10s) before turning charger off."""
        if self.soft_stop_running:
            return
        self.soft_stop_running = True
        self.async_set_updated_data(self._build_state_snapshot())

        async def _ramp_down_worker() -> None:
            try:
                while self._is_charger_on():
                    cur = int(self._get_float(self.cfg.get(CONF_CHARGER_CURRENT_NUMBER), 6))
                    if cur <= 6:
                        break
                    await self._set_charger_current(max(6, cur - 1))
                    await asyncio.sleep(10)
                await self._set_charger_switch(False)
                await self._set_charger_current(6)
            finally:
                self.climate_started_socket = False
                self.soft_stop_running = False
                self.async_set_updated_data(self._build_state_snapshot())

        self._soft_stop_task = self.hass.async_create_task(_ramp_down_worker())

    async def async_safe_restart_ha(self) -> None:
        """Soft-stop active charging before restarting Home Assistant."""
        if self._is_charger_on():
            await self.async_soft_stop()
            if self._soft_stop_task:
                await self._soft_stop_task
            await asyncio.sleep(2)
        await self.hass.services.async_call("homeassistant", "restart")

    async def async_shift_weekend_time(self, minutes: int) -> None:
        """Shift weekend departure time by +/- minutes."""
        t_str = str(self.settings["weekend_end_time"])
        parts = [int(p) for p in t_str.split(":")]
        base = dt_util.now().replace(hour=parts[0], minute=parts[1], second=0, microsecond=0)
        shifted = base + timedelta(minutes=minutes)
        self.settings["weekend_end_time"] = shifted.strftime("%H:%M:%S")
        await self.async_save_settings()

    async def async_shift_manual_datetime(self, minutes: int) -> None:
        """Shift manual departure datetime by +/- minutes."""
        raw = self.settings.get("manual_end_datetime")
        base = dt_util.parse_datetime(raw) if raw else dt_util.now()
        if base is None:
            base = dt_util.now()
        shifted = dt_util.as_local(base) + timedelta(minutes=minutes)
        self.settings["manual_end_datetime"] = shifted.isoformat()
        await self.async_save_settings()

    # ------------------------------------------------------------------
    # Calculations & Telemetry Helpers
    # ------------------------------------------------------------------
    def is_day_voltage_mode(self, now_local: datetime | None = None) -> bool:
        """Return True between 10:00 and 18:00."""
        now_local = now_local or dt_util.now()
        return 10 <= now_local.hour < 18

    def get_active_min_voltage(self, now_local: datetime | None = None) -> int:
        """Return active minimum voltage threshold (Day or Night)."""
        if self.is_day_voltage_mode(now_local):
            return int(self.settings["min_voltage_day"])
        return int(self.settings["min_voltage_night"])

    async def async_set_active_min_voltage(self, value: float) -> None:
        """Save user's manual Min V adjustment to Day or Night memory slot."""
        val_int = int(round(value))
        if self.is_day_voltage_mode():
            self.settings["min_voltage_day"] = val_int
        else:
            self.settings["min_voltage_night"] = val_int
        await self.async_save_settings()

    def get_6h_avg_voltage(self) -> float:
        """Calculate 6-hour rolling mean grid voltage."""
        if not self._voltage_history:
            v = self._get_float(self.cfg.get(CONF_GRID_VOLTAGE_SENSOR), 225.0)
            return v if v is not None else 225.0
        total = sum(v for _, v in self._voltage_history)
        return round(total / len(self._voltage_history), 1)

    def get_12v_min_7d(self) -> float | None:
        """Return 7-day minimum 12V battery voltage."""
        if not self._v12_history:
            return self.v12_current
        return round(min(v for _, v in self._v12_history), 1)

    def get_charger_realtime_power_kw(self) -> float:
        """Calculate live EV charger power in kW (current * grid voltage)."""
        if not self._is_charger_on():
            return 0.0
        amp = self._get_float(self.cfg.get(CONF_CHARGER_CURRENT_SENSOR), 0.0) or 0.0
        volt = self._get_float(self.cfg.get(CONF_GRID_VOLTAGE_SENSOR), 220.0) or 220.0
        return round((amp * volt) / 1000.0, 2)

    async def _update_ema_grid_capacity(self) -> None:
        """Self-learning EMA estimation of grid capacity (kW) down to V_min."""
        p_kw = self._get_float(self.cfg.get(CONF_GRID_POWER_SENSOR))
        v_cur = self._get_float(self.cfg.get(CONF_GRID_VOLTAGE_SENSOR))
        if p_kw is None or v_cur is None or p_kw < 1.5:
            return
        v_min = float(self.get_active_min_voltage())
        max_amp = int(self.settings["max_grid_current"])
        hardware_max_kw = (max_amp * v_cur) / 1000.0
        v_idle_est = self.get_6h_avg_voltage()
        v_idle = max(v_idle_est, v_cur + 2.0)
        drop_per_kw = (v_idle - v_cur) / p_kw
        raw_cap = (v_idle - v_min) / drop_per_kw if drop_per_kw > 0.3 else hardware_max_kw
        clamped_cap = max(1.3, min(raw_cap, hardware_max_kw))
        prev = float(self.settings["estimated_grid_capacity_kw"])
        self.settings["estimated_grid_capacity_kw"] = round(prev * 0.85 + clamped_cap * 0.15, 2)
        await self._store.async_save(self.settings)

    def get_estimated_battery(self) -> int:
        """Live SOC estimation between JLR cloud syncs using charger kWh."""
        base_soc = self._get_float(self.cfg.get(CONF_CAR_BATTERY_SENSOR), 0.0) or 0.0
        anchor_soc = self.anchor_soc if self.anchor_soc is not None else base_soc
        cur_kwh = self._get_float(self.cfg.get(CONF_CHARGER_ENERGY_SENSOR))
        if cur_kwh is None or self.anchor_kwh <= 0 or cur_kwh <= self.anchor_kwh:
            return int(round(anchor_soc))
        delta_kwh = cur_kwh - self.anchor_kwh
        added_pct = (delta_kwh * IPACE_CHARGING_EFFICIENCY / IPACE_USABLE_BATTERY_KWH) * 100.0
        return int(min(100, round(anchor_soc + added_pct)))

    def get_target_soc(self, now_local: datetime | None = None) -> int:
        """Determine target SOC for weekday vs weekend (switches at 18:00)."""
        now_local = now_local or dt_util.now()
        wd = now_local.weekday()
        target_day = (wd + 1) % 7 if now_local.hour >= 18 else wd
        raw = (
            int(self.settings["weekend_target_soc"])
            if target_day in (5, 6)
            else int(self.settings["weekday_target_soc"])
        )
        return min(raw, int(self.settings["global_max_soc"]))

    def get_warmup_duration(self) -> int:
        """Calculate battery preheat duration (min) with +4°C post-charge thermal inertia."""
        t = self.forecast_min_temp
        if self.last_charge_ended is not None:
            if (dt_util.now() - self.last_charge_ended).total_seconds() < 14400:
                t += 4.0
        if t > 0:
            return 0
        if t >= -1:
            return 20
        if t >= -3:
            return 30
        if t >= -5:
            return 40
        if t >= -7:
            return 50
        if t >= -9:
            return 65
        if t >= -11:
            return 80
        if t >= -13:
            return 95
        if t >= -15:
            return 110
        if t >= -17:
            return 125
        if t >= -19:
            return 140
        if t >= -21:
            return 150
        if t >= -23:
            return 160
        if t >= -25:
            return 170
        return 180

    def get_warmup_target_current(self, now_local: datetime | None = None) -> int:
        """Two-stage PTC heater current: 25 min peak boost, then ambient maintenance."""
        now_local = now_local or dt_util.now()
        max_cap = int(self.settings["max_grid_current"])
        boost_amp = int(self.settings["warmup_boost_current"])
        is_boost = (
            self.warmup_active
            and self.warmup_started_at is not None
            and (now_local - self.warmup_started_at).total_seconds() < 1500
        )
        if is_boost:
            return min(boost_amp, max_cap)
        t = self._get_weather_temp()
        if t >= -1:
            base = 7
        elif t >= -3:
            base = 8
        elif t >= -5:
            base = 9
        elif t >= -7:
            base = 10
        elif t >= -9:
            base = 11
        elif t >= -11:
            base = 12
        elif t >= -13:
            base = 13
        elif t >= -15:
            base = 14
        elif t >= -17:
            base = 15
        else:
            base = 16
        return min(base, max_cap)

    def get_night_target_current(self, now_local: datetime | None = None) -> int:
        """Calculate optimal night current (A) spread across available grid hours."""
        target_soc = float(self.get_target_soc(now_local))
        soc = float(self.get_estimated_battery())
        needed_pct = max(0.0, target_soc - soc)
        if needed_pct <= 0:
            return 6
        safe_hours = max(0.25, self.available_grid_hours)
        kwh_needed = needed_pct * IPACE_EFFECTIVE_KWH_PER_PCT
        kw_needed = kwh_needed / safe_hours
        volt = self._get_float(self.cfg.get(CONF_GRID_VOLTAGE_SENSOR), 220.0) or 220.0
        amps = math.ceil((kw_needed * 1000.0) / volt)
        max_cap = int(self.settings["max_grid_current"])
        return max(6, min(amps, max_cap))

    def get_active_warmup_end(self, now_local: datetime | None = None) -> datetime:
        """Return target departure datetime."""
        now_local = now_local or dt_util.now()
        if self.settings.get("manual_schedule_enabled") and self.settings.get("manual_end_datetime"):
            dt_val = dt_util.parse_datetime(self.settings["manual_end_datetime"])
            if dt_val is not None:
                return dt_util.as_local(dt_val)
        parts = [int(p) for p in str(self.settings["weekend_end_time"]).split(":")]
        end_today = now_local.replace(hour=parts[0], minute=parts[1], second=0, microsecond=0)
        if end_today < now_local:
            return end_today + timedelta(days=1)
        return end_today

    def get_logic_summary(self) -> tuple[str, str]:
        """Generate human-readable status & explanation for dashboard informer."""
        now_local = dt_util.now()
        charging = self._is_charger_on()
        conn = self._get_str(self.cfg.get(CONF_CHARGER_STATUS_SENSOR), "Available")
        target_soc = self.get_target_soc(now_local)
        cur_soc = self.get_estimated_battery()
        needed = max(0, target_soc - cur_soc)
        kwh = round(needed * IPACE_EFFECTIVE_KWH_PER_PCT, 1)
        avail_h = round(self.available_grid_hours, 1)
        cap_kw = round(float(self.settings["estimated_grid_capacity_kw"]), 1)
        avg_v = int(round(self.get_6h_avg_voltage()))
        grid_kw = self._get_float(self.cfg.get(CONF_GRID_POWER_SENSOR))
        mins = now_local.hour * 60 + now_local.minute
        is_morning_catchup = 390 <= mins < 600

        night_window_h = min(self.available_grid_hours, 7.0)
        possible_pct = round((night_window_h * max(1.3, cap_kw)) / IPACE_EFFECTIVE_KWH_PER_PCT, 1)
        shortfall = max(0.0, needed - possible_pct)

        if self.soft_stop_running:
            primary = "Плавна зупинка зарядки (Soft-Stop)"
        elif self.delay_end_time is not None:
            primary = "Очікування підтвердження дії (10 сек)"
        elif conn == "Available":
            primary = "Кабель не підключено (очікування)"
        elif self.warmup_active:
            w_lim = min(int(self.settings["global_max_soc"]), target_soc + 10)
            primary = f"Активний прогрів (ліміт до {w_lim}%)"
        elif charging and grid_kw is not None and grid_kw < 0.1:
            primary = "Блекаут: підживлення від АКБ на 6 А"
        elif charging and self.settings["night_tariff_enabled"] and is_morning_catchup:
            primary = f"Ранкова дозарядка до 10:00 (ліміт {target_soc - 9}%)"
        elif charging and self.settings["night_tariff_enabled"]:
            primary = f"Нічна зарядка до {target_soc}% (фініш о 06:30)"
        elif charging:
            primary = f"Ручна швидка зарядка (до {target_soc}%)"
        elif needed <= 0:
            primary = f"Авто заряджено ({cur_soc}% із {target_soc}%)"
        elif not self.settings["night_tariff_enabled"]:
            primary = "Нічний тариф вимкнено (ручний режим)"
        elif shortfall >= 10.0:
            extra_steps = int((shortfall - 10.0) // 5) + 1
            start_m = max(1080, 1410 - (extra_steps * 60))
            primary = f"План: ранній старт о {start_m // 60:02d}:{start_m % 60:02d} (недобір ~{int(round(shortfall))}%)"
        elif (
            shortfall == 0.0
            and avg_v > float(self.settings["strong_grid_voltage"])
            and needed <= 25
            and self.available_grid_hours > 4.5
        ):
            if 60 <= mins < 390:
                primary = "Нічний тариф: очікування старту (до 06:30)"
            else:
                primary = "План: старт о 01:00 (сильна мережа)"
        else:
            if mins >= 1410 or mins < 390:
                primary = "Нічний тариф: очікування старту (до 06:30)"
            else:
                primary = "План: старт о 23:30 (нічний тариф)"


        if needed > 0:
            secondary = f"Треба +{needed}% ({kwh} кВт·год) • Світла: {avail_h} год • Лінія: {cap_kw} кВт ({avg_v} В)"
        else:
            secondary = f"Світла до ранку: {avail_h} год • Лінія: {cap_kw} кВт ({avg_v} В)"
        return primary, secondary

    def _build_state_snapshot(self) -> dict[str, Any]:
        """Compile snapshot dictionary for all sensors."""
        now_local = dt_util.now()
        delay_rem = 0
        if self.delay_end_time is not None:
            delay_rem = max(0, int(round((self.delay_end_time - now_local).total_seconds())))
        hint_active = (
            self.double_tap_hint_until is not None and now_local < self.double_tap_hint_until
        )
        primary, secondary = self.get_logic_summary()
        return {
            "delay_countdown": delay_rem,
            "double_tap_hint": hint_active,
            "logic_primary": primary,
            "logic_secondary": secondary,
        }

    # ------------------------------------------------------------------
    # Weather & Calendar Fetchers
    # ------------------------------------------------------------------
    async def _async_update_weather(self) -> None:
        """Fetch hourly forecast minimum temperature for the next 4 hours."""
        weather_entity = self.cfg.get(CONF_WEATHER_ENTITY)
        if not weather_entity:
            return
        cur_temp = self._get_weather_temp()
        try:
            resp = await self.hass.services.async_call(
                "weather",
                "get_forecasts",
                {"entity_id": weather_entity, "type": "hourly"},
                blocking=True,
                return_response=True,
            )
            forecast_list = resp.get(weather_entity, {}).get("forecast", [])
            temps = [cur_temp] + [
                float(item["temperature"])
                for item in forecast_list[:4]
                if "temperature" in item
            ]
            self.forecast_min_temp = round(min(temps), 1)
        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.debug("Weather forecast fetch failed: %s", err)
            self.forecast_min_temp = cur_temp

    async def _async_update_calendar(self) -> None:
        """Calculate available grid hours until 06:30 (with 3-night fallback) & 24h bar."""
        cal_entity = self.cfg.get(CONF_OUTAGES_CALENDAR)
        now_local = dt_util.now()
        end_dt = now_local.replace(hour=6, minute=30, second=0, microsecond=0)
        if now_local >= end_dt:
            end_dt += timedelta(days=1)
        total_window_h = max(0.0, (end_dt - now_local).total_seconds() / 3600.0)

        if not cal_entity:
            self.available_grid_hours = round(total_window_h, 2)
            self.forecast_source = "Без календаря (24/7)"
            self.timeline_24h = "1" * 24
            self.timeline_start_hour = now_local.hour
            return

        start_query = (now_local - timedelta(days=3)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        end_query = now_local.replace(minute=0, second=0, microsecond=0) + timedelta(hours=24)

        try:
            resp = await self.hass.services.async_call(
                "calendar",
                "get_events",
                {
                    "entity_id": cal_entity,
                    "start_date_time": start_query.isoformat(),
                    "end_date_time": end_query.isoformat(),
                },
                blocking=True,
                return_response=True,
            )
            events = resp.get(cal_entity, {}).get("events", [])
        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.debug("Calendar fetch failed: %s", err)
            self.available_grid_hours = round(total_window_h, 2)
            return

        parsed_events: list[tuple[datetime, datetime]] = []
        for ev in events:
            ev_s = dt_util.parse_datetime(str(ev.get("start")))
            ev_e = dt_util.parse_datetime(str(ev.get("end")))
            if ev_s and ev_e:
                parsed_events.append((dt_util.as_local(ev_s), dt_util.as_local(ev_e)))

        # 1. Available hours until 06:30
        midnight = (
            (now_local + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
            if now_local.hour >= 12
            else now_local.replace(hour=0, minute=0, second=0, microsecond=0)
        )
        outage_sec = 0.0
        has_tomorrow = False
        for ev_s, ev_e in parsed_events:
            if ev_e > midnight:
                has_tomorrow = True
            s = max(now_local, ev_s)
            e = min(end_dt, ev_e)
            if e > s:
                outage_sec += (e - s).total_seconds()

        if not has_tomorrow and now_local.hour >= 18 and end_dt > midnight:
            hist_outage_sec = 0.0
            for d in (1, 2, 3):
                w_start = midnight - timedelta(days=d)
                w_end = end_dt - timedelta(days=d)
                for ev_s, ev_e in parsed_events:
                    s = max(w_start, ev_s)
                    e = min(w_end, ev_e)
                    if e > s:
                        hist_outage_sec += (e - s).total_seconds()
            outage_sec += hist_outage_sec / 3.0
            self.forecast_source = "Середнє за 3 останні ночі"
        else:
            self.forecast_source = "Офіційний графік"

        self.available_grid_hours = round(max(0.0, total_window_h - (outage_sec / 3600.0)), 2)

        # 2. 24-hour timeline bar
        base_dt = now_local.replace(minute=0, second=0, microsecond=0)
        bars: list[str] = []
        for h in range(24):
            h_start = base_dt + timedelta(hours=h)
            h_end = h_start + timedelta(hours=1)
            sec = 0.0
            for ev_s, ev_e in parsed_events:
                s = max(h_start, ev_s)
                e = min(h_end, ev_e)
                if e > s:
                    sec += (e - s).total_seconds()
            if sec >= 3000:
                bars.append("0")
            elif sec > 300:
                bars.append("2")
            elif h_start >= midnight and not has_tomorrow:
                bars.append("3")
            else:
                bars.append("1")
        self.timeline_24h = "".join(bars)
        self.timeline_start_hour = now_local.hour

    # ------------------------------------------------------------------
    # Entity State & Service Helpers
    # ------------------------------------------------------------------
    def _is_charger_on(self) -> bool:
        sw = self.cfg.get(CONF_CHARGER_SWITCH)
        if not sw:
            return False
        st = self.hass.states.get(sw)
        return st is not None and st.state == "on"

    def _get_float(self, entity_id: str | None, default: float | None = None) -> float | None:
        if not entity_id:
            return default
        st = self.hass.states.get(entity_id)
        if not st or st.state in ("unknown", "unavailable", "none", ""):
            return default
        try:
            return float(st.state)
        except ValueError:
            return default

    def _get_str(self, entity_id: str | None, default: str = "") -> str:
        if not entity_id:
            return default
        st = self.hass.states.get(entity_id)
        return st.state if st else default

    def _get_weather_temp(self) -> float:
        w = self.cfg.get(CONF_WEATHER_ENTITY)
        if not w:
            return 0.0
        st = self.hass.states.get(w)
        if not st:
            return 0.0
        try:
            return float(st.attributes.get("temperature", 0.0))
        except (TypeError, ValueError):
            return 0.0

    async def _set_charger_switch(self, turn_on: bool) -> None:
        sw = self.cfg.get(CONF_CHARGER_SWITCH)
        if not sw:
            return
        service = "turn_on" if turn_on else "turn_off"
        await self.hass.services.async_call("switch", service, {"entity_id": sw})

    async def _set_charger_current(self, amps: int) -> None:
        num = self.cfg.get(CONF_CHARGER_CURRENT_NUMBER)
        if not num:
            return
        await self.hass.services.async_call(
            "number", "set_value", {"entity_id": num, "value": int(amps)}
        )

    async def _send_mobile_notification(self, title: str, message: str) -> None:
        srv = str(self.cfg.get(CONF_MOBILE_NOTIFY_SERVICE, "")).strip()
        if not srv:
            return
        srv_name = srv.replace("notify.", "")
        try:
            await self.hass.services.async_call(
                "notify", srv_name, {"title": title, "message": message}
            )
        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.debug("Notify failed: %s", err)

    async def _send_launch_app_command(self) -> None:
        srv = str(self.cfg.get(CONF_MOBILE_NOTIFY_SERVICE, "")).strip()
        if not srv:
            return
        srv_name = srv.replace("notify.", "")
        try:
            await self.hass.services.async_call(
                "notify",
                srv_name,
                {
                    "message": "command_launch_app",
                    "data": {
                        "package_name": IPACE_APP_PACKAGE,
                        "ttl": 0,
                        "priority": "high",
                    },
                },
            )
        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.debug("Launch app command failed: %s", err)
