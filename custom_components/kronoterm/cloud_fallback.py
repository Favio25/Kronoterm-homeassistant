"""Rebuild register values from the regular Cloud pages.

Most Cloud entities read the raw register list (TopPage 5 / Subpage 3). When
the cloud does not return that list, the same readings are still present on the
regular pages, so they are mapped back to their register addresses here.
Registers without a known equivalent (COP, SCOP, load, operating hours, ...)
are left out, which keeps their entities unavailable instead of wrong.
"""

from __future__ import annotations

from collections.abc import Mapping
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


def _number(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _temperature(value: Any) -> float | None:
    number = _number(value)
    return None if number is None or number <= NOT_CONNECTED_MAX else number


def _integer(value: Any) -> int | None:
    number = _number(value)
    return None if number is None else int(number)


def _temperatures_and_config(data: Mapping[str, Any]) -> Mapping[str, Any]:
    """Return the status block, which every regular page carries."""
    for page in ("system_data", "shortcuts", "loop1", "dhw", "main_settings"):
        config = _mapping(_mapping(data.get(page)).get("TemperaturesAndConfig"))
        if config:
            return config
    return {}


def register_values_from_pages(data: Mapping[str, Any]) -> dict[int, float | int]:
    """Map values of the regular Cloud pages to register addresses."""
    values: dict[int, float | int | None] = {}

    config = _temperatures_and_config(data)
    for key, address in CONFIG_TEMPERATURES.items():
        values[address] = _temperature(config.get(key))
    for key, address in CONFIG_STATUSES.items():
        values[address] = _integer(config.get(key))

    system = _mapping(data.get("system_data"))
    functions = system.get("CurrentFunctionData")
    current = _mapping(functions[0]) if isinstance(functions, list) and functions else {}
    for key, address in FUNCTION_TEMPERATURES.items():
        values[address] = _temperature(current.get(key))
    values[SYSTEM_PRESSURE_ADDRESS] = _number(current.get("heating_system_pressure"))

    circles = system.get("SystemData")
    for circle in circles if isinstance(circles, list) else []:
        circle = _mapping(circle)
        address = CIRCLE_MODES.get(circle.get("circle_id"))
        if address is not None:
            values[address] = _integer(circle.get("circle_mode"))

    for page, addresses in PAGE_OFFSETS.items():
        circle = _mapping(_mapping(data.get(page)).get("HeatingCircleData"))
        for key, address in zip(("circle_eco_offset", "circle_comfort_offset"), addresses):
            values[address] = _number(circle.get(key))

    return {address: value for address, value in values.items() if value is not None}


def has_register_list(main: Any) -> bool:
    """Return True when the cloud delivered the raw register list."""
    return bool(_mapping(main).get("ModbusReg"))


def with_page_fallback(data: Mapping[str, Any]) -> dict[str, Any]:
    """Return the main page, with registers missing from it filled in.

    Registers delivered by the cloud always win over the rebuilt ones.
    """
    main = dict(_mapping(data.get("main")))
    registers = list(main.get("ModbusReg") or [])
    known = {register.get("address") for register in registers}
    registers.extend(
        {"address": address, "value": value}
        for address, value in register_values_from_pages(data).items()
        if address not in known
    )
    main["ModbusReg"] = registers
    return main
