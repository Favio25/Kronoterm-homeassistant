"""Read register values from the regular Cloud pages.

Cloud entities look values up by register address. The regular pages are the
primary source and are mapped to those addresses here. The raw register list
(TopPage 5 / Subpage 3), which the cloud may refuse with "Access denied!", only
adds registers without a known equivalent, such as COP, SCOP and load.
Without that list, those entities are unavailable instead of wrong.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from math import isfinite
from typing import Any

# The cloud reports about -60 °C for sensors that are not connected.
NOT_CONNECTED_MAX = -59.0

# TemperaturesAndConfig key -> register address
CONFIG_TEMPERATURES = {
    "outside_temp": 2103,
}
CONFIG_STATUSES = {
    "working_function": 2001,
    "actual_additional_source_on": 2002,
    "reserve_source_on": 2003,
    "alt_source_on": 2004,
    "error": 2006,
    "annual_winter_mode_on": 2007,
    "defrost_on": 2011,
    "circle_1_circ_pump": 2045,
    "circle_2_circ_pump": 2055,
    "circle_3_circ_pump": 2065,
    "circle_4_circ_pump": 2075,
}
# CurrentFunctionData key -> register address
FUNCTION_TEMPERATURES = {
    "pv_temp": 2101,  # return line, heat pump inlet
    "dv_temp": 2104,  # supply line, heat pump outlet
    "in_temp": 2105,  # compressor inlet
    "out_temp": 2106,  # compressor outlet
}
SYSTEM_PRESSURE_ADDRESS = 2326
OPERATING_HOURS = {
    "compressorHeating": 2090,
    "compressorBoiler": 2091,
    "additionalSource1": 2095,
    "heatingOnNo": 2155,
    "coolingOnNo": 2156,
    "tapWaterOnNo": 2157,
    "defrostNo": 2158,
}
# SystemData circle_id -> operation mode register (0 off, 1 normal, 2 schedule)
CIRCLE_MODES = {1: 2042, 2: 2052, 3: 2062, 4: 2072, 5: 2026}
# page -> (eco offset register, comfort offset register)
PAGE_OFFSETS = {
    "loop1": (2047, 2048),
    "loop2": (2057, 2058),
    "loop3": (2067, 2068),
    "loop4": (2077, 2078),
    "dhw": (2030, 2031),
    "pool": (2086, 2087),
}


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def successful_page(value: Any) -> Mapping[str, Any]:
    """Some API errors arrive as HTTP 200 with a failure result."""
    page = _mapping(value)
    return page if page.get("result", "success") == "success" else {}


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if isfinite(number) else None


def _temperature(value: Any) -> float | None:
    number = _number(value)
    return number if number is not None and NOT_CONNECTED_MAX < number <= 150 else None


def _integer(value: Any) -> int | None:
    number = _number(value)
    return int(number) if number is not None and number.is_integer() else None


def _nonnegative(value: Any) -> float | None:
    number = _number(value)
    return number if number is not None and number >= 0 else None


def _temperatures_and_config(data: Mapping[str, Any]) -> Mapping[str, Any]:
    """Return the status block, which every regular page carries."""
    config = {}
    for page in ("system_data", "shortcuts", "loop1", "dhw", "main_settings", "loop2", "loop3", "loop4"):
        block = successful_page(data.get(page)).get("TemperaturesAndConfig")
        for key, value in _mapping(block).items():
            if value is not None:
                config.setdefault(key, value)
    return config


def register_values_from_pages(data: Mapping[str, Any]) -> dict[int, float | int]:
    """Map values of the regular Cloud pages to register addresses."""
    values: dict[int, float | int | None] = {}

    config = _temperatures_and_config(data)
    for key, address in CONFIG_TEMPERATURES.items():
        values[address] = _temperature(config.get(key))
    for key, address in CONFIG_STATUSES.items():
        value = _integer(config.get(key))
        maximum = {2001: 8, 2006: 3, 2007: 2}.get(address, 1)
        if value is not None and 0 <= value <= maximum:
            values[address] = value
    if _integer(config.get("alt_source_temp_visible")) == 1:
        values[2107] = _temperature(config.get("alt_source_temp"))

    system = successful_page(data.get("system_data"))
    functions = system.get("CurrentFunctionData")
    current = _mapping(functions[0]) if isinstance(functions, list) and functions else {}
    for key, address in FUNCTION_TEMPERATURES.items():
        values[address] = _temperature(current.get(key))
    values[SYSTEM_PRESSURE_ADDRESS] = _nonnegative(current.get("heating_system_pressure"))
    settings = _mapping(successful_page(data.get("main_settings")).get("AdvancedSettings"))
    values[2325] = _nonnegative(settings.get("heating_system_pressure"))
    counters = _mapping(successful_page(data.get("operating_hours")).get("OperatingHours"))
    for field, address in OPERATING_HOURS.items():
        values[address] = _nonnegative(counters.get(field))
    values[2129] = _nonnegative(data.get("inverter_watts"))

    circles = system.get("SystemData")
    for raw_circle in circles if isinstance(circles, list) else []:
        circle = _mapping(raw_circle)
        address = CIRCLE_MODES.get(_integer(circle.get("circle_id")))
        mode = _integer(circle.get("circle_mode"))
        if address is not None and mode in (0, 1, 2):
            values[address] = mode

    for page, addresses in PAGE_OFFSETS.items():
        circle = _mapping(successful_page(data.get(page)).get("HeatingCircleData"))
        mode = _integer(circle.get("circle_mode"))
        if mode in (0, 1, 2) and page != "pool":
            circle_id = 5 if page == "dhw" else int(page[-1])
            values.setdefault(CIRCLE_MODES[circle_id], mode)
        if page.startswith("loop"):
            index = int(page[-1]) - 1
            if _integer(circle.get("circle_KT_thermostat_active")) == 1:
                values[2160 + index] = _temperature(circle.get("circle_termo_temp"))
            pump = _integer(circle.get("circle_circ_pump"))
            if pump in (0, 1):
                values.setdefault(CONFIG_STATUSES[f"circle_{index + 1}_circ_pump"], pump)
        for key, address, low, high in (
            ("circle_eco_offset", addresses[0], -10, 0),
            ("circle_comfort_offset", addresses[1], 0, 10),
        ):
            offset = _number(circle.get(key))
            if offset is not None and low <= offset <= high:
                values[address] = offset

    return {address: value for address, value in values.items() if value is not None}


def raw_registers(main: Any) -> dict[int, dict]:
    """Keep valid, unique raw rows and their metadata for fallback."""
    rows = successful_page(main).get("ModbusReg")
    registers = {}
    for raw_row in rows if isinstance(rows, list) else ():
        row = _mapping(raw_row)
        address = _integer(row.get("address"))
        if address is not None and row.get("value") not in (None, ""):
            registers.setdefault(address, {**row, "address": address})
    return registers


def has_register_list(main: Any) -> bool:
    """Return True when the cloud delivered the raw register list."""
    return bool(raw_registers(main))


def with_page_registers(data: Mapping[str, Any]) -> dict[str, Any]:
    """Return the main page with registers read from the regular pages.

    The register list, when delivered, only adds addresses the pages lack.
    """
    main = dict(_mapping(data.get("main")))
    values = register_values_from_pages(data)
    registers = raw_registers(main)
    for address, value in values.items():
        registers[address] = {"address": address, "value": value, "source": "cloud_page"}
    main["ModbusReg"] = list(registers.values())
    return main


def portal_time(page: Any) -> datetime | None:
    """The graph API uses the portal's local calendar and hour."""
    page = successful_page(page)
    try:
        day, month, year = map(int, page["date"].split("."))
        hour, minute, second = map(int, page["time"].split(":"))
        return datetime(year, month, day, hour, minute, second)
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None


def inverter_sample(payload: Any, now: datetime, *, hour_offset: int = 0) -> float | None:
    """Use only the last measured watt sample of the requested portal hour."""
    trend = _mapping(successful_page(payload).get("trend_data"))
    times, watts = trend.get("x"), trend.get("V29")
    if (
        trend.get("type") != "hour"
        or not isinstance(times, list)
        or not isinstance(watts, list)
        or not times
        or len(times) != len(watts)
    ):
        return None
    seconds = _number(times[-1])
    if seconds is None or not 0 <= seconds < 3600:
        return None
    age = now.minute * 60 + now.second - (seconds + hour_offset * 3600)
    return _nonnegative(watts[-1]) if 0 <= age <= 180 else None
