"""Constants for the Jaguar I-PACE Smart Charging integration."""

DOMAIN = "ipace_smart_charger"

# Jaguar I-PACE hardware constants
IPACE_USABLE_BATTERY_KWH = 84.7
IPACE_CHARGING_EFFICIENCY = 0.90
IPACE_EFFECTIVE_KWH_PER_PCT = 0.94  # 84.7 / 100 / 0.90
IPACE_APP_PACKAGE = "com.jlr.jaguar.incontrolremote.appstore"

# Config flow keys — Step 1: Car & Climate
CONF_CAR_BATTERY_SENSOR = "car_battery_sensor"
CONF_CAR_12V_VOLTAGE_SENSOR = "car_12v_voltage_sensor"
CONF_WEATHER_ENTITY = "weather_entity"
CONF_MOBILE_NOTIFY_SERVICE = "mobile_notify_service"

# Config flow keys — Step 2: Charger (OCPP / EVSE)
CONF_CHARGER_SWITCH = "charger_switch"
CONF_CHARGER_CURRENT_NUMBER = "charger_current_number"
CONF_CHARGER_STATUS_SENSOR = "charger_status_sensor"
CONF_CHARGER_ENERGY_SENSOR = "charger_energy_sensor"
CONF_CHARGER_CURRENT_SENSOR = "charger_current_sensor"

# Config flow keys — Step 3: Grid & Inverter (Optional)
CONF_GRID_VOLTAGE_SENSOR = "grid_voltage_sensor"
CONF_GRID_POWER_SENSOR = "grid_power_sensor"
CONF_ESS_BATTERY_SENSOR = "ess_battery_sensor"
CONF_ESS_POWER_SENSOR = "ess_power_sensor"

# Config flow keys — Step 4: Outages Schedule (Optional)
CONF_OUTAGES_CALENDAR = "outages_calendar"

# Defaults
DEFAULT_MAX_CURRENT = 26
DEFAULT_MIN_VOLTAGE_DAY = 215
DEFAULT_MIN_VOLTAGE_NIGHT = 205
DEFAULT_VOLTAGE_HYSTERESIS = 5
DEFAULT_GLOBAL_MAX_SOC = 92
DEFAULT_WEEKDAY_TARGET_SOC = 60
DEFAULT_WEEKEND_TARGET_SOC = 80
DEFAULT_ESS_MIN_SOC = 50
DEFAULT_STRONG_GRID_VOLTAGE = 218
DEFAULT_WARMUP_BOOST_CURRENT = 25
DEFAULT_WEEKEND_END_TIME = "10:00:00"

# Connector valid states for charging/warmup
VALID_PLUGGED_STATES = {
    "Preparing",
    "Charging",
    "SuspendedEV",
    "SuspendedEVSE",
    "Finishing",
}
