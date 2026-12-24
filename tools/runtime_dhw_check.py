"""Exercise all DHW Cloud platforms in real Home Assistant with no network or device I/O."""

import asyncio
from importlib import import_module
import tempfile
from types import MappingProxyType

from homeassistant import loader
from homeassistant.components.climate.const import HVACMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.kronoterm import PLATFORMS
from custom_components.kronoterm.const import DOMAIN
from custom_components.kronoterm.coordinator import KronotermDHWCoordinator


def sample():
    """Minimal DHW Cloud response covering GlobalOverview, BasicData, StatusBar, and ShortcutsData."""
    return {
        "main": {
            "GlobalOverview": {
                "boiler_temp": "48.5",
                "inlet_air_temp": "17.2",
            },
            "BasicData": {
                "boiler_setpoint": "50.0",
                "boiler_eco_offset": "-2.0",
                "boiler_comf_offset": "3.0",
                "default_mode": 1,
            },
            "StatusBar": {
                "compressor_status": 3,
                "error_status": 0,
                "warning_status": 0,
                "add_src_status": 1,
                "reserve_source_status": 0,
            },
        },
        "shortcuts": {
            "ShortcutsData": {
                "luxury_shower_status": 0,
                "antilegionela_status": 1,
                "reserve_source_status": 0,
                "holiday_status": 0,
                "holiday_days": 5,
            }
        },
    }


async def check(hass: HomeAssistant) -> None:
    entry = ConfigEntry(
        entry_id="dhw_test",
        domain=DOMAIN,
        version=3,
        minor_version=1,
        title="DHW Test",
        source="user",
        data={
            "connection_type": "cloud",
            "system_type": "dhw",
            "username": "dummy",
            "password": "dummy",
        },
        options={},
        unique_id=None,
        discovery_keys=MappingProxyType({}),
        subentries_data=None,
    )
    coord = KronotermDHWCoordinator(hass, None, entry)
    hass.data[DOMAIN] = {entry.entry_id: coord}
    pages = sample()

    async def request(method, query, form=None, **kwargs):
        key = next(k for k, params in coord.api_queries_get.items() if params == query)
        assert method == "GET"
        result = pages[key]
        if isinstance(result, Exception):
            raise result
        return result

    coord._session_valid = True
    coord._request_with_retries = request
    await coord._async_fetch_info_once()

    async def poll():
        coord.async_set_updated_data(await coord._async_update_data())

    await poll()
    assert coord.last_update_duration_ms is not None
    assert coord.last_successful_update is not None
    assert coord.last_update_error is None

    entities = {}
    counts = {}
    properties = {
        "sensor": ("native_value",),
        "number": ("native_value",),
        "switch": ("is_on",),
        "climate": (
            "hvac_mode",
            "preset_mode",
            "native_current_temperature",
            "native_target_temperature",
        ),
    }
    for platform in PLATFORMS:
        module = import_module(f"custom_components.kronoterm.{platform}")
        items = []
        await module.async_setup_entry(hass, entry, lambda batch, _items=items, **kw: _items.extend(batch))
        counts[platform] = len(items)
        assert len({e.unique_id for e in items}) == len(items), platform
        for entity in items:
            entity.hass = hass
            entities[(platform, entity.translation_key)] = entity
            if entity.available:
                for prop in properties.get(platform, ()):
                    getattr(entity, prop)

    assert counts["sensor"] == 13, counts
    assert counts["climate"] == 1, counts
    assert counts["switch"] == 4, counts
    assert counts["number"] == 3, counts
    for empty_platform in ("binary_sensor", "select", "button", "text"):
        assert counts[empty_platform] == 0, (empty_platform, counts[empty_platform])

    for key, expected in {
        "dhw_current_temperature": 48.5,
        "dhw_target_temperature": 50.0,
        "dhw_inlet_air_temperature": 17.2,
        "dhw_compressor_status": "running",
        "dhw_error_status": "no_error",
        "dhw_warning_status": "no_warning",
        "dhw_additional_source_status": "electric_heater",
        "dhw_reserve_source_status": "off",
        "diagnostic_transport": "dhw_cloud",
    }.items():
        assert entities[("sensor", key)].native_value == expected, key

    climate = entities[("climate", "dhw_temperature")]
    assert climate.native_current_temperature == 48.5
    assert climate.native_target_temperature == 50.0
    assert climate.native_temperature_unit == "°C"
    assert climate.hvac_mode == HVACMode.HEAT
    assert climate.preset_mode == "normal"
    for attr in ("current_temperature", "target_temperature", "temperature_unit"):
        assert attr not in type(climate).__dict__, (type(climate).__name__, attr)

    written_modes = []

    async def fake_set_mode(mode):
        written_modes.append(mode)
        return True

    coord.async_set_dhw_default_mode = fake_set_mode
    await climate.async_set_hvac_mode(HVACMode.OFF)
    assert written_modes == [0], written_modes

    pages["main"]["BasicData"]["default_mode"] = 0
    await poll()
    assert climate.hvac_mode == HVACMode.OFF
    assert climate.preset_mode == "off"

    assert not entities[("switch", "dhw_luxury_shower")].is_on
    assert entities[("switch", "dhw_antilegionella")].is_on
    assert not entities[("switch", "dhw_reserve_source")].is_on
    assert not entities[("switch", "dhw_holiday")].is_on

    assert entities[("number", "dhw_eco_offset")].native_value == -2.0
    assert entities[("number", "dhw_comfort_offset")].native_value == 3.0
    assert entities[("number", "update_interval")]._attr_native_max_value == 3600

    # Total outage must raise UpdateFailed and record last_update_error.
    pages["main"] = UpdateFailed("timeout")
    pages["shortcuts"] = UpdateFailed("timeout")
    try:
        await coord._async_update_data()
    except UpdateFailed:
        assert coord.last_update_error == "UpdateFailed"
    else:
        raise AssertionError("Expected UpdateFailed on total DHW Cloud outage")

    print("PASS: DHW Cloud platform entities", counts, "total", sum(counts.values()))
    print("PASS: sensors, climate native temps & mode write, switches, numbers, outage metrics")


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
