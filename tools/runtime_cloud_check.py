"""Exercise all Cloud platforms in real Home Assistant with no network or device I/O."""

import asyncio
from importlib import import_module
import tempfile
from types import MappingProxyType
from unittest.mock import AsyncMock

from homeassistant import loader
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.kronoterm import PLATFORMS
from custom_components.kronoterm.cloud_pages import OPERATING_HOURS
from custom_components.kronoterm.const import DOMAIN
from custom_components.kronoterm.coordinator import KronotermMainCoordinator
from custom_components.kronoterm.diagnostics import async_get_config_entry_diagnostics


def sample():
    """Reduced December 24 Cloud responses, with a nonzero offset for coverage."""
    config = {
        "working_function": 0, "annual_winter_mode_on": 1, "error": 0,
        "defrost_on": 0, "actual_additional_source_on": 0, "reserve_source_on": 0,
        "alt_source_on": 0, "circle_1_circ_pump": 1, "circle_2_circ_pump": 1,
        "outside_temp": "1.1", "circle_1_installed": 1, "circle_2_installed": 1,
        "heating_circle_1_temp": "44.0", "heating_circle_2_temp": "22.9",
        "tap_water_installed": 1, "tap_water_temp": "39.8",
        "alt_source_temp_visible": 1, "alt_source_temp": "41.7",
    }
    data = {
        "main": {"result": "failure", "desc": "Error (Access denied!)"},
        "info": {"TemperaturesAndConfig": config, "InfoData": {"pumpModel": "ADAPT 0416"}},
        "shortcuts": {"ShortcutsData": {"heatpump_on": 1}},
        "system_data": {
            "date": "24. 12. 2026", "time": "09:48:24",
            "TemperaturesAndConfig": config,
            "CurrentFunctionData": [{"pv_temp": "39.5", "dv_temp": "44.8",
                                     "in_temp": "-4.3", "out_temp": "96.7",
                                     "heating_system_pressure": "1.1"}],
            "SystemData": [{"circle_id": i, "circle_mode": 2} for i in (0, 1, 2, 5)],
        },
        "main_settings": {"AdvancedSettings": {"regime": 259, "main_mode": 0,
                                                "heating_system_pressure": 1.3}},
        "operating_hours": {"OperatingHours": {
            "compressorHeating": 17318, "compressorBoiler": 4617, "additionalSource1": 4,
            "heatingOnNo": 9635, "coolingOnNo": 0, "tapWaterOnNo": 5084, "defrostNo": 6,
        }},
        "timeline": {"SystemConfiguration": {"measured_inverter_power_enabled": 1}},
        "hourly_power": {"trend_data": {"type": "hour", "x": [2824, 2884],
                                        "V29": [2017, 1944]}},
        "consumption": {"trend_consumption": {"CompHeating": [1.5]}},
    }
    for zone in ("loop1", "loop2", "dhw", "reservoir"):
        data[zone] = {"TemperaturesAndConfig": config, "HeatingCircleData": {
            "circle_temp": "42", "circle_calc_temp": "40.5",
            "circle_mode": 2, "circle_eco_offset": -1.5,
            "circle_comfort_offset": 0, "circle_termo_temp": "22.9",
            "circle_KT_thermostat_active": int(zone == "loop2"),
        }}
    return data


async def check(hass):
    entry = ConfigEntry(
        entry_id="test", domain=DOMAIN, version=3, minor_version=1, title="Test", source="user",
        data={"connection_type": "cloud", "username": "dummy", "password": "dummy"},
        options={}, unique_id=None, discovery_keys=MappingProxyType({}), subentries_data=None,
    )
    c = KronotermMainCoordinator(hass, None, entry)
    hass.data[DOMAIN] = {entry.entry_id: c}
    pages = sample()
    requests = []

    async def request(method, query, form=None, **kwargs):
        key = next(k for k, params in c.api_queries_get.items() if params == query)
        requests.append(key)
        if key == "hourly_power":
            assert method == "POST"
            assert dict(form) == {"year": "2026", "d1": "358", "d2": "9",
                                  "type": "hour", "aValues[]": "29"}
        elif key != "consumption":
            assert method == "GET"
        result = pages.get(key, {})
        if isinstance(result, Exception):
            raise result
        return result

    c._session_valid = True
    c._request_with_retries = request
    c._sync_previous_day_statistics = AsyncMock()

    async def poll():
        requests.clear()
        c.async_set_updated_data(await c._async_update_data_with_metrics())

    await poll()
    assert c.last_update_duration_ms is not None
    assert c.last_successful_update is not None
    assert c.last_update_error is None
    await c._async_fetch_info_once()
    entities = {}
    counts = {}
    properties = {
        "sensor": ("native_value",), "number": ("native_value",), "text": ("native_value",),
        "binary_sensor": ("is_on",), "switch": ("is_on",), "select": ("current_option",),
        "climate": ("hvac_mode", "preset_mode", "native_current_temperature", "native_target_temperature"),
    }
    for platform in PLATFORMS:
        module = import_module(f"custom_components.kronoterm.{platform}")
        items = []
        await module.async_setup_entry(hass, entry, lambda batch, _items=items, **kw: _items.extend(batch))
        counts[platform] = len(items)
        assert items and len({e.unique_id for e in items}) == len(items), platform
        for entity in items:
            entity.hass = hass
            entities[(platform, entity.translation_key)] = entity
            if entity.available:
                for prop in properties.get(platform, ()):
                    getattr(entity, prop)

    def sensor(key):
        return entities["sensor", key]

    for name, value in {
        "hp_inlet_temperature": 39.5, "hp_outlet_temperature": 44.8,
        "temperature_compressor_inlet": -4.3, "temperature_compressor_outlet": 96.7,
        "temperature_outside": 1.1, "alternative_source_temperature": 41.7,
        "system_pressure_setting": 1.3, "heating_system_pressure": 1.1,
        "operation_regime": "heating", "working_function": "heating",
        "error_warning": "no_error", "current_heating_cooling_power": 1944,
        "loop_2_thermostat_temperature": 22.9, "operating_hours_compressor_heating": 17318,
        "operating_hours_compressor_dhw": 4617, "operating_hours_additional_source_1": 4,
        "compressor_activations_heating": 9635, "compressor_activations_cooling": 0,
        "activations_boiler": 5084, "activations_defrost": 6,
        "loop_1_current_setpoint": 40.5, "dhw_current_setpoint": 40.5,
    }.items():
        assert sensor(name).available and sensor(name).native_value == value, name
    assert sensor("hp_outlet_temperature").unique_id == "test_kronoterm_hp_outlet_temperature"
    assert sensor("working_function").unique_id == "test_kronoterm_enum_2001"
    assert ("sensor", "loop_1_thermostat_temperature") not in entities
    assert entities["binary_sensor", "circulation_loop_1"].is_on
    assert not entities["binary_sensor", "defrost_status"].is_on
    assert entities["number", "loop_1_eco_offset"].native_value == -1.5
    assert entities["number", "dhw_comfort_offset"].native_value == 0
    loop = entities["climate", "loop_1_temperature"]
    dhw_climate = entities["climate", "dhw_temperature"]
    reservoir_climate = entities["climate", "reservoir_temperature"]
    assert loop.hvac_mode == "heat" and loop.preset_mode == "AUTO"
    assert dhw_climate.hvac_mode == "heat" and reservoir_climate.hvac_mode == "heat"
    assert loop.native_temperature_unit == "°C"
    for (platform, _key), entity in entities.items():
        if platform == "climate":
            for attr in ("current_temperature", "target_temperature", "temperature_unit"):
                assert attr not in type(entity).__dict__, (type(entity).__name__, attr)
    for name in ("cop_value", "scop_value", "hp_load", "current_heating_cooling_capacity",
                 "electrical_energy_heating_dhw", "heating_energy_heating_dhw"):
        assert not sensor(name).available and sensor(name).native_value is None, name
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert not diag["raw_register_list_available"] and 2104 in diag["direct_cloud_addresses"]

    pages["system_data"]["SystemData"][1]["circle_mode"] = 0
    pages["dhw"]["HeatingCircleData"]["circle_mode"] = 0
    pages["reservoir"]["HeatingCircleData"]["circle_mode"] = 0
    pages["system_data"]["TemperaturesAndConfig"].update(error=3, defrost_on=1)
    pages["operating_hours"] = UpdateFailed("mock timeout")
    pages["hourly_power"] = UpdateFailed("mock timeout")
    await poll()
    assert "timeline" not in requests
    assert "loop2" in requests
    assert "loop3" not in requests
    assert "loop4" not in requests
    assert "pool" not in requests
    assert sensor("loop_1_current_setpoint").native_value is None
    assert loop.hvac_mode == "off" and loop.preset_mode == "OFF"
    assert dhw_climate.hvac_mode == "off" and dhw_climate.preset_mode == "OFF"
    assert reservoir_climate.hvac_mode == "off" and reservoir_climate.preset_mode == "OFF"
    assert sensor("error_warning").native_value == "notice"
    assert entities["binary_sensor", "defrost_status"].is_on
    assert not sensor("activations_boiler").available
    assert not sensor("current_heating_cooling_power").available
    assert sensor("hp_inlet_temperature").available

    raw = {address: 42 for address in OPERATING_HOURS.values()}
    raw.update({2104: 11, 2129: 2000, 2329: 8600, 2371: 398})
    pages["main"] = {"result": "success", "ModbusReg": [
        {"address": address, "value": value} for address, value in raw.items()
    ]}
    await poll()
    assert not {"timeline", "hourly_power", "operating_hours"}.intersection(requests)
    assert sensor("hp_outlet_temperature").native_value == 44.8
    assert sensor("current_heating_cooling_power").native_value == 2000
    assert sensor("activations_boiler").native_value == 42
    assert sensor("cop_value").native_value == 3.98
    pages["system_data"] = UpdateFailed("mock timeout")
    await poll()
    assert sensor("hp_outlet_temperature").native_value == 11
    assert not sensor("heating_system_pressure").available
    assert sensor("system_pressure_setting").native_value == 1.3
    assert loop.hvac_mode == "heat" and loop.preset_mode == "AUTO"

    pages["main"] = {"result": "failure"}
    pages["shortcuts"] = pages["main_settings"] = UpdateFailed("mock timeout")
    pages["consumption"] = UpdateFailed("mock timeout")
    pages["timeline"] = {"SystemConfiguration": {"measured_inverter_power_enabled": 0}}
    c._has_inverter_power = None
    await poll()
    assert "timeline" in requests and "hourly_power" not in requests
    assert not sensor("system_pressure_setting").available
    assert not sensor("hp_outlet_temperature").available
    assert sensor("energy_heating").native_value is None
    assert sensor("energy_combined").native_value is None
    assert entities["select", "operational_mode"].current_option is None
    for (platform, key), entity in entities.items():
        if platform == "switch":
            assert not entity.available, key
            _ = entity.is_on
    print("PASS: Cloud platform entities", counts, "total", sum(counts.values()))
    print("PASS: access denied, fresh power, optional timeouts, IDs, modes, recovery, diagnostics")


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
