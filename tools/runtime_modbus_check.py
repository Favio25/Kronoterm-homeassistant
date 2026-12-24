"""Exercise all Modbus platforms in real Home Assistant with no network or device I/O."""

import asyncio
from importlib import import_module
import json
from pathlib import Path
import tempfile
from types import MappingProxyType
from unittest.mock import AsyncMock

from homeassistant import loader
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from custom_components.kronoterm.const import DOMAIN
from custom_components.kronoterm.modbus_coordinator import ModbusCoordinator
from custom_components.kronoterm.register_map import RegisterMap


def sample_registers():
    values = {
        2001: (0, 0),
        2002: (0, 0),       # additional_source bit 0
        2003: (0, 0),       # reserve_source_status
        2004: (0, 0),       # alternative_source_status
        2006: (2, 2),       # Alarm -> "error"
        2011: (1, 1),       # defrost_status = ON
        2012: (1, 1),       # system_on
        2013: (0, 0),       # operation_program_select
        2014: (0, 0),       # system_temperature_correction
        2015: (0, 0),       # dhw_quick_heating_enable
        2016: (0, 0),       # additional_source_enable
        2017: (2, 2),       # mode_switch (HEAT)
        2018: (0, 0),       # reserve_source_enable
        2023: (50.0, 500),  # dhw_setpoint
        2024: (50.0, 500),  # dhw_current_setpoint
        2026: (1, 1),       # dhw_operation_mode
        2028: (2, 2),       # circulation_pump (bit 0=OFF), dhw_circulation_pump (bit 1=ON)
        2038: (1, 1),       # main_pump_status = ON
        2040: (-2.0, -20),  # hp_eco_offset
        2041: (1.5, 15),    # hp_comfort_offset
        2042: (2, 2),       # loop_1_operation_mode
        2045: (1, 1),       # circulation_loop_1 = ON
        2047: (-1.0, -10),  # loop_1_eco_offset
        2048: (1.0, 10),    # loop_1_comfort_offset
        2088: (0, 0),       # alternative_source_pump
        2102: (48.0, 480),  # dhw_temperature
        2103: (3.5, 35),    # temperature_outside
        2130: (35.0, 350),  # loop_1_temp
        2160: (21.5, 215),  # loop_1_thermostat_temperature
        2187: (22.0, 220),  # loop_1_room_setpoint
        2301: (0, 0),       # thermal_disinfection
        2328: (0, 0),       # dhw_circulation_pump
    }
    return {
        "main": {
            "ModbusReg": [
                {"address": addr, "value": val, "raw": raw}
                for addr, (val, raw) in values.items()
            ]
        }
    }


async def check(hass):
    entry = ConfigEntry(
        entry_id="modbus_test",
        domain=DOMAIN,
        version=3,
        minor_version=1,
        title="Modbus Test",
        source="user",
        data={"connection_type": "modbus", "transport": "tcp", "host": "mock.invalid", "unit_id": 20},
        options={"scan_interval_seconds": 30},
        unique_id=None,
        discovery_keys=MappingProxyType({}),
        subentries_data=None,
    )
    coordinator = ModbusCoordinator(hass, entry)
    map_path = Path(__file__).resolve().parents[1] / "custom_components/kronoterm/kronoterm.json"
    coordinator.register_map = RegisterMap(json.loads(map_path.read_text(encoding="utf-8")))
    coordinator.shared_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}, "name": "Kronoterm"}
    coordinator._connected = True
    coordinator.loop1_installed = True
    coordinator.tap_water_installed = True
    coordinator.loop1_current_temp_address = 2130
    coordinator.loop1_thermostat_address = 2160
    coordinator.async_set_updated_data(sample_registers())
    hass.data[DOMAIN] = {entry.entry_id: coordinator}

    platforms = ("sensor", "binary_sensor", "switch", "climate", "select", "number")
    entities = {}
    counts = {}
    for platform in platforms:
        module = import_module(f"custom_components.kronoterm.{platform}")
        items = []
        await module.async_setup_entry(hass, entry, lambda batch, _items=items, **kw: _items.extend(batch))
        counts[platform] = len(items)
        assert items and len({e.unique_id for e in items}) == len(items), platform
        for entity in items:
            entity.hass = hass
            entities[(platform, entity.translation_key)] = entity

    # Binary sensors must decode direct flags and bitmasks accurately.
    assert entities["binary_sensor", "defrost_status"].is_on is True
    assert entities["binary_sensor", "main_pump_status"].is_on is True
    assert entities["binary_sensor", "circulation_loop_1"].is_on is True
    assert entities["binary_sensor", "circulation_pump"].is_on is False
    assert entities["binary_sensor", "dhw_circulation_pump"].is_on is True

    # Error enum value 2 must map to "error" matching translations.
    assert entities["sensor", "error_warning"].native_value == "error"

    # Switches must inherit CoordinatorEntity and reflect updated coordinator state.
    hp_switch = entities["switch", "heatpump_switch"]
    assert isinstance(hp_switch, CoordinatorEntity)
    assert hp_switch.is_on is True
    updated = sample_registers()
    for row in updated["main"]["ModbusReg"]:
        if row["address"] == 2012:
            row["value"] = 0
            row["raw"] = 0
    coordinator.async_set_updated_data(updated)
    assert hp_switch.is_on is False

    # HP offset numbers must exist and write to registers 2040 / 2041.
    assert entities["number", "hp_eco_offset"].native_value == -2.0
    assert entities["number", "hp_comfort_offset"].native_value == 1.5
    coordinator.write_register_by_address = AsyncMock(return_value=True)
    assert await coordinator.async_set_offset(0, "hp_eco_offset", -3.0)
    assert await coordinator.async_set_offset(0, "hp_comfort_offset", 2.0)
    assert coordinator.write_register_by_address.await_args_list[0].args == (2040, -30)
    assert coordinator.write_register_by_address.await_args_list[1].args == (2041, 20)

    # Modbus climate entities must use native HA temperature properties with zero deprecations.
    loop1 = entities["climate", "loop_1_temperature"]
    assert loop1.native_temperature_unit == "°C"
    assert loop1.native_current_temperature == 21.5
    assert loop1.native_target_temperature == 22.0
    for (platform, _key), entity in entities.items():
        if platform == "climate":
            for attr in ("current_temperature", "target_temperature", "temperature_unit"):
                assert attr not in type(entity).__dict__, (type(entity).__name__, attr)

    print("PASS: Modbus platform entities", counts, "total", sum(counts.values()))
    print("PASS: CoordinatorEntity switches, error enum, HP offsets, native climate properties")


async def main():
    with tempfile.TemporaryDirectory() as directory:
        hass = HomeAssistant(directory)
        loader.async_setup(hass)
        try:
            await check(hass)
        finally:
            await hass.async_block_till_done()
            await hass.async_stop()


asyncio.run(main())
