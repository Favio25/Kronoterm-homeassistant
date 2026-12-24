"""Offline regression tests for the v1.7.6 bugfix and hardening changes."""

from __future__ import annotations

import ast
import asyncio
from datetime import datetime, timedelta
from enum import IntFlag
import __future__
import importlib.util
import json
import logging
import math
import re
import sys
import textwrap
from types import SimpleNamespace
import types
from typing import Any, Dict, List, Optional
import unittest
from unittest.mock import AsyncMock, Mock

from test_reported_issues import COMPONENT, class_method_source, function_source, source


def _load_module(name: str):
    spec = importlib.util.spec_from_file_location(
        f"kronoterm_v176_{name}", COMPONENT / f"{name}.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _exec_energy_classes():
    class _CoordinatorEntity:
        def __init__(self, coordinator):
            self.coordinator = coordinator

    class _SensorEntity:
        pass

    class _DeviceClass:
        ENERGY = "energy"
        POWER = "power"

    class _StateClass:
        TOTAL_INCREASING = "total_increasing"
        MEASUREMENT = "measurement"

    tree = ast.parse(source("energy.py"))
    selected = [
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.ClassDef))
        and node.name
        in {
            "_get_daily_energy",
            "KronotermDailyEnergySensor",
            "KronotermDailyEnergyCombinedSensor",
        }
    ]
    namespace = {
        "Any": Any,
        "Dict": Dict,
        "List": List,
        "Optional": Optional,
        "math": math,
        "CoordinatorEntity": _CoordinatorEntity,
        "SensorEntity": _SensorEntity,
        "SensorDeviceClass": _DeviceClass,
        "SensorStateClass": _StateClass,
        "daily_energy_unique_id": lambda entry_id, key: f"{entry_id}_{key}",
        "combined_energy_unique_id": lambda entry_id, keys: f"{entry_id}_combined",
        "calculated_power_unique_id": lambda entry_id, keys: f"{entry_id}_calc_power",
        "dt_util": SimpleNamespace(now=lambda: datetime(2026, 12, 24, 12, 0)),
        "_LOGGER": logging.getLogger(__name__),
    }
    exec(
        compile(ast.Module(body=selected, type_ignores=[]), "energy.py", "exec"),
        namespace,
    )
    return namespace


class EnergySensorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ns = _exec_energy_classes()
        self.entry = SimpleNamespace(entry_id="e1")

    def _make_daily(self, data):
        coordinator = SimpleNamespace(config_entry=self.entry, data=data)
        return self.ns["KronotermDailyEnergySensor"](
            coordinator, "energy_heating", {}, "CompHeating"
        )

    def _make_combined(self, data):
        coordinator = SimpleNamespace(config_entry=self.entry, data=data)
        return self.ns["KronotermDailyEnergyCombinedSensor"](
            coordinator, "energy_combined", {}, ["CompHeating", "CompTapWater"]
        )

    def test_state_class_is_total_increasing(self) -> None:
        self.assertEqual(self._make_daily({})._attr_state_class, "total_increasing")
        self.assertEqual(self._make_combined({})._attr_state_class, "total_increasing")

    def test_missing_or_null_consumption_returns_none_without_crash(self) -> None:
        for payload in (
            None,
            {},
            {"consumption": None},
            {"consumption": {"result": "failure"}},
            {"consumption": {"trend_consumption": None}},
            {"consumption": {"trend_consumption": {}}},
            {"consumption": {"trend_consumption": {"CompHeating": []}}},
            {"consumption": {"trend_consumption": {"CompHeating": ["bad"]}}},
            {"consumption": {"trend_consumption": {"CompHeating": [float("nan")]}}},
        ):
            with self.subTest(payload=payload):
                self.assertIsNone(self._make_daily(payload).native_value)
                self.assertIsNone(self._make_combined(payload).native_value)

    def test_genuine_zero_and_combined_partial_values(self) -> None:
        payload = {"consumption": {"trend_consumption": {"CompHeating": [0.0]}}}
        self.assertEqual(self._make_daily(payload).native_value, 0.0)
        self.assertEqual(self._make_combined(payload).native_value, 0.0)

        payload2 = {
            "consumption": {
                "trend_consumption": {
                    "CompHeating": [1.2, 2.3456],
                    "CompTapWater": [1.1],
                }
            }
        }
        self.assertEqual(self._make_daily(payload2).native_value, 2.346)
        self.assertEqual(self._make_combined(payload2).native_value, 3.446)


class CloudCoordinatorTests(unittest.TestCase):
    def test_inverter_sample_hour_offset(self) -> None:
        pages = _load_module("cloud_pages")
        now = datetime(2026, 12, 24, 10, 0, 30)
        fresh_prev = {"trend_data": {"type": "hour", "x": [3570], "V29": [1820]}}
        stale_prev = {"trend_data": {"type": "hour", "x": [3400], "V29": [1820]}}
        self.assertEqual(pages.inverter_sample(fresh_prev, now, hour_offset=-1), 1820)
        self.assertIsNone(pages.inverter_sample(stale_prev, now, hour_offset=-1))
        self.assertIsNone(pages.inverter_sample(fresh_prev, now))

    def test_fetch_inverter_power_falls_back_to_previous_hour(self) -> None:
        pages = _load_module("cloud_pages")
        method = class_method_source(
            "coordinator.py", "KronotermMainCoordinator", "_fetch_inverter_power"
        )
        ns = {
            "Any": Any,
            "portal_time": pages.portal_time,
            "successful_page": pages.successful_page,
            "inverter_sample": pages.inverter_sample,
            "timedelta": timedelta,
            "UpdateFailed": RuntimeError,
            "ClientError": RuntimeError,
            "asyncio": asyncio,
            "_LOGGER": logging.getLogger(__name__),
        }
        exec(method, ns)
        calls = []

        async def request(method_name, query, form=None, attempts=1):
            calls.append(dict(form or []))
            if dict(form or []).get("d2") == "10":
                return {"trend_data": {"type": "hour", "x": [], "V29": []}}
            return {"trend_data": {"type": "hour", "x": [3570], "V29": [1750]}}

        coord = SimpleNamespace(
            _has_inverter_power=True,
            api_queries_get={"timeline": {"t": "1"}, "hourly_power": {"p": "1"}},
            _request_with_retries=request,
        )
        result = asyncio.run(
            ns["_fetch_inverter_power"](
                coord, {"date": "24. 12. 2026", "time": "10:00:30"}
            )
        )
        self.assertEqual(result, 1750)
        self.assertEqual([c["d2"] for c in calls], ["10", "9"])

    def test_concurrent_401_relogins_only_once(self) -> None:
        class FakeClientResponseError(Exception):
            def __init__(self, status):
                super().__init__(f"HTTP {status}")
                self.status = status

        class _Resp:
            def __init__(self, status):
                self.status = status

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        class _Session:
            def __init__(self):
                self.requests = 0

            def get(self, *args, **kwargs):
                self.requests += 1
                # First two concurrent calls fail with 401; retries succeed.
                return _Resp(401 if self.requests <= 2 else 200)

        method = class_method_source(
            "coordinator.py", "KronotermBaseCoordinator", "_request_with_retries"
        )
        ns = {
            "Dict": Dict,
            "Any": Any,
            "Optional": Optional,
            "MAX_RETRY_ATTEMPTS": 3,
            "REQUEST_TIMEOUT": 10,
            "RETRY_DELAY_BASE": 2,
            "ClientResponseError": FakeClientResponseError,
            "ClientError": Exception,
            "UpdateFailed": RuntimeError,
            "aiohttp": SimpleNamespace(ClientTimeout=lambda total: total),
            "asyncio": asyncio,
            "random": SimpleNamespace(uniform=lambda a, b: 0),
            "_LOGGER": logging.getLogger(__name__),
        }
        exec(method, ns)

        login_calls = 0
        session = _Session()

        async def perform_login():
            nonlocal login_calls
            await asyncio.sleep(0.01)
            login_calls += 1
            coord._auth_generation += 1

        async def process_response(resp, http_method, query):
            if resp.status in (401, 403):
                await asyncio.sleep(0)
                raise FakeClientResponseError(resp.status)
            return {"result": "success"}

        coord = SimpleNamespace(
            base_url="https://example.invalid",
            _basic_auth_header=None,
            _use_web_session=True,
            _auth_lock=asyncio.Lock(),
            _auth_generation=0,
            session=session,
            _get_page_cookies=lambda q: {},
            _get_headers=lambda: {},
            _process_response=process_response,
            _perform_login=perform_login,
        )

        async def run():
            return await asyncio.gather(
                ns["_request_with_retries"](coord, "GET", {"a": "1"}),
                ns["_request_with_retries"](coord, "GET", {"a": "2"}),
            )

        results = asyncio.run(run())
        self.assertEqual(results, [{"result": "success"}, {"result": "success"}])
        self.assertEqual(login_calls, 1)

    def test_total_cloud_outage_raises_update_failed(self) -> None:
        class FakeUpdateFailed(Exception):
            pass

        pages = _load_module("cloud_pages")
        main_method = class_method_source(
            "coordinator.py", "KronotermMainCoordinator", "_async_update_data"
        )
        dhw_method = class_method_source(
            "coordinator.py", "KronotermDHWCoordinator", "_async_update_data"
        )
        ns = {
            "Dict": Dict,
            "Any": Any,
            "asyncio": asyncio,
            "time": SimpleNamespace(monotonic=lambda: 0.0),
            "UpdateFailed": FakeUpdateFailed,
            "OPERATING_HOURS": pages.OPERATING_HOURS,
            "raw_registers": pages.raw_registers,
            "with_page_registers": pages.with_page_registers,
            "_LOGGER": logging.getLogger(__name__),
        }
        main_ns = dict(ns)
        dhw_ns = dict(ns)
        exec(main_method, main_ns)
        exec(dhw_method, dhw_ns)

        async def always_fail(*args, **kwargs):
            raise FakeUpdateFailed("down")

        main_coord = SimpleNamespace(
            _session_valid=True,
            api_queries_get={k: {k: "1"} for k in (
                "main", "shortcuts", "loop1", "loop2", "dhw", "reservoir",
                "loop3", "loop4", "pool", "main_settings", "system_data",
                "operating_hours",
            )},
            _request_with_retries=always_fail,
            _report_register_list=Mock(),
            _fetch_inverter_power=AsyncMock(return_value=None),
            _fetch_consumption=AsyncMock(return_value=None),
            _sync_previous_day_statistics=AsyncMock(),
            _record_update_success=Mock(),
            _record_update_error=Mock(),
            data=None,
        )
        with self.assertRaises(FakeUpdateFailed):
            asyncio.run(main_ns["_async_update_data"](main_coord))
        main_coord._record_update_error.assert_called_once()
        main_coord._record_update_success.assert_not_called()

        # One surviving page should still succeed (no outage false positive).
        async def partial_ok(_method, query):
            if query == {"shortcuts": "1"}:
                return {"TemperaturesAndConfig": {"outside_temp": "5.0"}}
            raise FakeUpdateFailed("timeout")

        main_coord._request_with_retries = partial_ok
        result = asyncio.run(main_ns["_async_update_data"](main_coord))
        self.assertIsInstance(result["shortcuts"], dict)
        main_coord._record_update_success.assert_called_once()

        dhw_coord = SimpleNamespace(
            _session_valid=True,
            api_queries_get={"main": {"m": "1"}, "shortcuts": {"s": "1"}},
            _request_with_retries=always_fail,
            _record_update_success=Mock(),
            _record_update_error=Mock(),
        )
        with self.assertRaises(FakeUpdateFailed):
            asyncio.run(dhw_ns["_async_update_data"](dhw_coord))
        dhw_coord._record_update_error.assert_called_once()
        dhw_coord._record_update_success.assert_not_called()

    def test_coordinators_do_not_pass_shadowed_update_method(self) -> None:
        base_init = class_method_source(
            "coordinator.py", "KronotermBaseCoordinator", "__init__"
        )
        modbus_init = class_method_source(
            "modbus_coordinator.py", "ModbusCoordinator", "__init__"
        )
        self.assertNotIn("update_method=", base_init)
        self.assertNotIn("update_method=", modbus_init)

    def test_fetch_consumption_uses_dt_util_and_offset_rounds(self) -> None:
        fetch_src = class_method_source(
            "coordinator.py", "KronotermMainCoordinator", "_fetch_consumption"
        )
        self.assertIn("dt_util.now().date()", fetch_src)
        self.assertNotIn("datetime.now().date()", fetch_src)

        offset_src = class_method_source(
            "coordinator.py", "KronotermMainCoordinator", "async_set_main_temp_offset"
        )
        ns = {"_LOGGER": logging.getLogger(__name__)}
        exec(offset_src, ns)
        sent = []

        async def send(key, form):
            sent.append(dict(form)["param_value"])
            return True

        coord = SimpleNamespace(_send_set_request=send)
        asyncio.run(ns["async_set_main_temp_offset"](coord, 1.6))
        asyncio.run(ns["async_set_main_temp_offset"](coord, -1.6))
        self.assertEqual(sent, ["2", "-2"])


class ModbusFixesTests(unittest.TestCase):
    def test_batch_post_processing_is_outside_batch_loop(self) -> None:
        method_src = class_method_source(
            "modbus_coordinator.py", "ModbusCoordinator", "_async_update_data"
        )
        tree = ast.parse(textwrap.dedent(method_src))
        batch_loop = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.For)
            and isinstance(node.target, ast.Tuple)
            and [elt.id for elt in node.target.elts]
            == ["batch_start", "batch_count", "batch_regs"]
        )
        nested_loops = [
            node
            for node in ast.walk(batch_loop)
            if isinstance(node, ast.For)
            and isinstance(node.target, ast.Tuple)
            and [elt.id for elt in node.target.elts] == ["reg_def", "raw_value"]
        ]
        self.assertEqual(nested_loops, [])

    def test_group_registers_respects_max_batch_for_value32(self) -> None:
        method_src = class_method_source(
            "modbus_coordinator.py", "ModbusCoordinator", "_group_registers_into_batches"
        )
        ns = {}
        exec(textwrap.dedent(method_src), ns)
        reg1 = SimpleNamespace(type="Value", address=2358)
        reg2 = SimpleNamespace(
            type="Value32", address=2361, register32_high=2361, register32_low=2362
        )
        batches = ns["_group_registers_into_batches"](
            None, [reg1, reg2], max_gap=5, max_batch=4
        )
        self.assertEqual(len(batches), 2)
        self.assertEqual((batches[0][0], batches[0][1]), (2358, 1))
        self.assertEqual((batches[1][0], batches[1][1]), (2361, 2))

    def test_async_initialize_closes_client_on_failure(self) -> None:
        method_src = class_method_source(
            "modbus_coordinator.py", "ModbusCoordinator", "async_initialize"
        )
        fake_client = SimpleNamespace(connect=AsyncMock(return_value=True), close=Mock())
        ns = {
            "_LOGGER": logging.getLogger(__name__),
            "UpdateFailed": RuntimeError,
            "AsyncModbusTcpClient": lambda **kw: fake_client,
            "AsyncModbusSerialClient": lambda **kw: fake_client,
            "Path": lambda p: SimpleNamespace(parent=SimpleNamespace(__truediv__=lambda *a: None)),
            "RegisterMap": Mock(),
            "json": json,
        }
        exec(textwrap.dedent(method_src), ns)
        coord = SimpleNamespace(
            transport="tcp",
            host="mock.invalid",
            port=502,
            timeout=1,
            unit_id=20,
            _tcp_packet_normalizer=None,
            _connected=False,
            client=None,
            _detect_register_set=AsyncMock(side_effect=RuntimeError("boom")),
        )
        with self.assertRaises(RuntimeError):
            asyncio.run(ns["async_initialize"](coord))
        fake_client.close.assert_called_once()
        self.assertFalse(coord._connected)

    def test_update_data_reconnects_when_disconnected(self) -> None:
        class FakeUpdateFailed(Exception):
            pass

        class FakeModbusException(Exception):
            pass

        method_src = class_method_source(
            "modbus_coordinator.py", "ModbusCoordinator", "_async_update_data"
        )
        reg = SimpleNamespace(
            address=2103, type="Value", name_en="temperature_outside",
            unit="°C", scale=0.1,
        )
        fake_result = SimpleNamespace(isError=lambda: False, registers=[55])
        fake_client = SimpleNamespace(
            connected=False,
            connect=AsyncMock(return_value=True),
            read_holding_registers=AsyncMock(return_value=fake_result),
            close=Mock(),
        )
        ns = {
            "Dict": Dict,
            "Any": Any,
            "time": SimpleNamespace(time=lambda: 0.0, monotonic=lambda: 0.0),
            "_LOGGER": logging.getLogger(__name__),
            "UpdateFailed": FakeUpdateFailed,
            "ModbusException": FakeModbusException,
            "documented_to_modbus_address": lambda a: a - 1,
            "combine_u16_words": lambda high, low: (high << 16) | low,
            "PERFORMANCE_FACTOR_NAMES": set(),
            "normalize_performance_factor": lambda v: v,
        }
        exec(textwrap.dedent(method_src), ns)
        coord = SimpleNamespace(
            client=fake_client,
            _connected=False,
            unit_id=20,
            register_map=SimpleNamespace(get_sensors=lambda: [reg], get_controls=lambda: []),
            _group_registers_into_batches=lambda regs: [(2103, 1, regs)],
            _async_select_thermal_scale=AsyncMock(),
            _update_feature_flags=Mock(),
            _record_update_success=Mock(),
            _record_update_error=Mock(),
        )
        data = asyncio.run(ns["_async_update_data"](coord))
        fake_client.connect.assert_awaited_once()
        self.assertTrue(coord._connected)
        self.assertEqual(data["main"]["ModbusReg"][0]["value"], 5.5)
        coord._record_update_success.assert_called_once()

        fake_client.read_holding_registers.side_effect = FakeModbusException("dropped")
        with self.assertRaises(FakeUpdateFailed):
            asyncio.run(ns["_async_update_data"](coord))
        self.assertFalse(coord._connected)
        coord._record_update_error.assert_called_once()

    def test_modbus_writes_hp_offsets_and_loop4_address(self) -> None:
        offset_src = class_method_source(
            "modbus_writes.py", "ModbusWriteMixin", "async_set_offset"
        )
        mode_src = class_method_source(
            "modbus_writes.py", "ModbusWriteMixin", "async_set_loop_mode_by_page"
        )
        ns = {"_LOGGER": logging.getLogger(__name__)}
        exec(textwrap.dedent(offset_src), ns)
        exec(textwrap.dedent(mode_src), ns)
        writes = []

        async def write(addr, value):
            writes.append((addr, value))
            return True

        coord = SimpleNamespace(
            write_register_by_address=write,
            loop4_operation_mode_address=2074,
        )
        self.assertTrue(asyncio.run(ns["async_set_offset"](coord, 0, "hp_eco_offset", -2.5)))
        self.assertTrue(asyncio.run(ns["async_set_offset"](coord, 0, "hp_comfort_offset", 1.5)))
        self.assertTrue(asyncio.run(ns["async_set_loop_mode_by_page"](coord, 8, 2)))
        self.assertEqual(writes, [(2040, -25), (2041, 15), (2074, 2)])

    def test_modbus_reads_shadowed_methods_removed_and_null_safe(self) -> None:
        reads = _load_module("modbus_reads")
        mixin = reads.ModbusReadMixin
        self.assertFalse(hasattr(mixin, "_group_registers_into_batches"))
        self.assertFalse(hasattr(mixin, "_read_register_address"))
        self.assertFalse(hasattr(mixin, "write_register_by_address"))
        obj = mixin()
        obj.data = {"main": None}
        self.assertIsNone(obj.get_register_value(2103))


class EntityFixesTests(unittest.TestCase):
    def test_switch_inherits_coordinator_entity_and_drops_dead_class(self) -> None:
        switch_src = source("switch.py")
        tree = ast.parse(switch_src)
        classes = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}
        self.assertNotIn("ReservoirEntitySwitch", classes)
        bases = [b.id for b in classes["KronotermModbusSwitch"].bases if isinstance(b, ast.Name)]
        self.assertEqual(bases, ["CoordinatorEntity", "SwitchEntity"])
        self.assertNotIn("self_coordinator", switch_src)

    def test_number_uses_native_unit_and_cloud_max_interval(self) -> None:
        num_src = source("number.py")
        self.assertNotIn("_attr_unit_of_measurement", num_src)
        self.assertIn("_attr_native_unit_of_measurement", num_src)
        self.assertIn("if config.page == 0 and not is_modbus:", num_src)

        cls_src = next(
            ast.get_source_segment(num_src, n)
            for n in ast.parse(num_src).body
            if isinstance(n, ast.ClassDef) and n.name == "CoordinatorUpdateIntervalNumber"
        )
        ns = {
            "NumberEntity": object,
            "NumberMode": SimpleNamespace(BOX="box"),
            "EntityCategory": SimpleNamespace(CONFIG="config"),
            "_LOGGER": logging.getLogger(__name__),
        }
        exec(cls_src, ns)
        cloud_coord = SimpleNamespace(
            system_type="cloud",
            config_entry=SimpleNamespace(entry_id="c1", options={}),
            shared_device_info={},
            update_interval=timedelta(seconds=300),
        )
        modbus_coord = SimpleNamespace(
            system_type="modbus",
            config_entry=SimpleNamespace(entry_id="m1", options={}),
            shared_device_info={},
            update_interval=timedelta(seconds=30),
        )
        self.assertEqual(ns["CoordinatorUpdateIntervalNumber"](cloud_coord)._attr_native_max_value, 3600)
        self.assertEqual(ns["CoordinatorUpdateIntervalNumber"](modbus_coord)._attr_native_max_value, 600)

    def test_climate_native_properties_zero_temp_and_cloud_hvac_mode(self) -> None:
        climate_src = source("climate.py")
        self.assertIn("_attr_native_temperature_unit = UnitOfTemperature.CELSIUS", climate_src)
        self.assertIn("if not _SUPPORTS_NATIVE_CLIMATE_TEMPS:", climate_src)
        self.assertNotIn("self.hass.config.units.temperature_unit", climate_src)

        tree = ast.parse(climate_src)
        classes = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}

        class _HVACMode:
            HEAT = "heat"
            COOL = "cool"
            AUTO = "auto"
            OFF = "off"

        class _Features(IntFlag):
            TARGET_TEMPERATURE = 1
            PRESET_MODE = 2

        class _Parent:
            def __init__(self, *, entry, coordinator, page=5, **kwargs):
                self.coordinator = coordinator
                self._page = page
                self._attr_hvac_modes = [_HVACMode.HEAT, _HVACMode.OFF]
                self.name = "Loop 1"

        ns = {
            "KronotermBaseClimate": _Parent,
            "ClimateEntityFeature": _Features,
            "HVACMode": _HVACMode,
            "_LOGGER": logging.getLogger(__name__),
            "Any": Any,
            "Optional": Optional,
        }
        mod = ast.Module(
            body=[classes["KronotermJsonClimate"], classes["KronotermLoopJsonClimate"]],
            type_ignores=[],
        )
        exec(
            compile(mod, "climate.py", "exec", flags=__future__.annotations.compiler_flag),
            ns,
        )
        coord = SimpleNamespace(
            data={
                "main": None,
                "loop1": {
                    "TemperaturesAndConfig": {"heating_circle_1_temp": 0.0},
                    "HeatingCircleData": {"circle_temp": 0},
                },
            },
            async_set_loop_mode_by_page=AsyncMock(return_value=True),
        )
        entity = ns["KronotermLoopJsonClimate"](
            entry=None,
            coordinator=coord,
            operation_mode_address=2042,
            data_key="loop1",
            current_temp_json_key="heating_circle_1_temp",
        )
        self.assertEqual(entity.native_current_temperature, 0.0)
        self.assertEqual(entity.native_target_temperature, 0.0)
        asyncio.run(entity.async_set_hvac_mode(_HVACMode.OFF))
        coord.async_set_loop_mode_by_page.assert_awaited_once_with(5, 0)

    def test_entities_base_handles_none_main(self) -> None:
        entities_src = source("entities.py")
        self.assertIn('main_data = self.coordinator.data.get("main") or {}', entities_src)


class ConfigFlowAndMetadataTests(unittest.TestCase):
    def _load_config_flow_with_stubs(self):
        created_sessions = []

        class _FakeSession:
            def __init__(self):
                self.closed = False
                self.detached = False

            def detach(self):
                self.detached = True

            async def close(self):
                self.closed = True

        def fake_create_session(hass, auto_cleanup=True):
            s = _FakeSession()
            created_sessions.append((s, auto_cleanup))
            return s

        class _ConfigFlow:
            def __init_subclass__(cls, **kwargs):
                super().__init_subclass__()

            def async_abort(self, *, reason):
                return {"type": "abort", "reason": reason}

            def async_update_reload_and_abort(self, entry, **kwargs):
                return {"type": "abort", "reason": "reconfigure_successful", "entry": entry, **kwargs}

            def async_show_form(self, **kwargs):
                return {"type": "form", **kwargs}

        class _OptionsFlow:
            def async_create_entry(self, *, title, data):
                return {"type": "create_entry", "title": title, "data": data}

            def async_show_form(self, **kwargs):
                return {"type": "form", **kwargs}

        # Minimal voluptuous stub for offline execution
        def _marker(key, default=None):
            return key

        vol_mod = types.ModuleType("voluptuous")
        vol_mod.Schema = lambda s: s
        vol_mod.Required = _marker
        vol_mod.Optional = _marker
        vol_mod.In = lambda v: v
        vol_mod.All = lambda *a: a
        vol_mod.Coerce = lambda t: t
        vol_mod.Range = lambda **kw: kw

        ha = types.ModuleType("homeassistant")
        ce = types.ModuleType("homeassistant.config_entries")
        ce.ConfigFlow = _ConfigFlow
        ce.OptionsFlow = _OptionsFlow
        ce.ConfigEntry = object
        core = types.ModuleType("homeassistant.core")
        core.callback = lambda f: f
        core.HomeAssistant = object
        const = types.ModuleType("homeassistant.const")
        const.CONF_USERNAME = "username"
        const.CONF_PASSWORD = "password"
        const.CONF_HOST = "host"
        const.CONF_PORT = "port"
        aiohttp_client = types.ModuleType("homeassistant.helpers.aiohttp_client")
        aiohttp_client.async_create_clientsession = fake_create_session
        selector = types.ModuleType("homeassistant.helpers.selector")
        selector.TextSelector = lambda cfg: ("TextSelector", cfg)
        selector.TextSelectorConfig = lambda **kw: kw
        selector.TextSelectorType = SimpleNamespace(PASSWORD="password")
        helpers_mod = types.ModuleType("homeassistant.helpers")
        er_mod = types.ModuleType("homeassistant.helpers.entity_registry")
        er_mod.EntityRegistry = object
        helpers_mod.entity_registry = er_mod
        aiohttp_mod = types.ModuleType("aiohttp")
        aiohttp_mod.ClientSession = _FakeSession
        aiohttp_mod.BasicAuth = lambda u, p: (u, p)
        aiohttp_mod.ClientError = Exception
        aiohttp_mod.ClientTimeout = lambda total=None: total
        pymodbus = types.ModuleType("pymodbus")
        pymodbus_client = types.ModuleType("pymodbus.client")
        pymodbus_client.AsyncModbusTcpClient = object
        pymodbus_client.AsyncModbusSerialClient = object

        pkg = types.ModuleType("kronoterm_cf_pkg")
        pkg.__path__ = [str(COMPONENT)]
        injected = {
            "voluptuous": vol_mod,
            "aiohttp": aiohttp_mod,
            "pymodbus": pymodbus,
            "pymodbus.client": pymodbus_client,
            "homeassistant": ha,
            "homeassistant.config_entries": ce,
            "homeassistant.core": core,
            "homeassistant.const": const,
            "homeassistant.helpers": helpers_mod,
            "homeassistant.helpers.entity_registry": er_mod,
            "homeassistant.helpers.aiohttp_client": aiohttp_client,
            "homeassistant.helpers.selector": selector,
            "kronoterm_cf_pkg": pkg,
        }
        saved = {k: sys.modules.get(k) for k in injected}
        sys.modules.update(injected)
        try:
            spec = importlib.util.spec_from_file_location(
                "kronoterm_cf_pkg.config_flow", COMPONENT / "config_flow.py"
            )
            mod = importlib.util.module_from_spec(spec)
            assert spec.loader is not None
            spec.loader.exec_module(mod)
            return mod, created_sessions
        finally:
            for k, v in saved.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v

    def test_options_flow_strips_credentials_and_skips_auth_when_unchanged(self) -> None:
        cf, _sessions = self._load_config_flow_with_stubs()
        entry = SimpleNamespace(
            entry_id="e1",
            data={"connection_type": "cloud", "system_type": "cloud", "username": "u", "password": "p"},
            options={"username": "old_u", "password": "old_p", "scan_interval_seconds": 300},
        )
        updated = []
        hass = SimpleNamespace(
            config_entries=SimpleNamespace(
                async_update_entry=lambda e, **kw: updated.append(kw)
            )
        )

        class _Flow(cf.KronotermOptionsFlowHandler):
            @property
            def config_entry(self):
                return entry

        flow = _Flow()
        flow.hass = hass
        cf.validate_credentials = AsyncMock(return_value=(None, "cloud"))

        # Only scan_interval changed -> no live validate_credentials, strips stale options creds
        res = asyncio.run(
            flow.async_step_init({"username": "old_u", "password": "", "scan_interval_seconds": 600})
        )
        cf.validate_credentials.assert_not_awaited()
        self.assertEqual(res["data"], {"scan_interval_seconds": 600})
        self.assertEqual(updated[-1]["data"]["username"], "old_u")
        self.assertEqual(updated[-1]["data"]["password"], "old_p")

        # Password changed -> validates and stores in entry.data, not entry.options
        res2 = asyncio.run(
            flow.async_step_init({"username": "new_u", "password": "new_p", "scan_interval_seconds": 120})
        )
        cf.validate_credentials.assert_awaited_once()
        self.assertEqual(res2["data"], {"scan_interval_seconds": 120})
        self.assertEqual(updated[-1]["data"]["username"], "new_u")
        self.assertEqual(updated[-1]["data"]["password"], "new_p")

    def test_reauth_and_reconfigure_strip_options_and_check_duplicates(self) -> None:
        cf, _sessions = self._load_config_flow_with_stubs()
        cf.validate_credentials = AsyncMock(return_value=(None, "cloud"))
        cf.disable_mode_specific_entities = AsyncMock()
        cf.enable_mode_specific_entities = AsyncMock()

        entry = SimpleNamespace(
            entry_id="e1",
            unique_id="old",
            data={"connection_type": "cloud", "system_type": "cloud", "username": "u", "password": "p"},
            options={"username": "stale", "password": "stale", "scan_interval_seconds": 180},
        )
        other = SimpleNamespace(
            entry_id="e2",
            unique_id=cf.cloud_config_unique_id("taken", "cloud"),
        )
        flow = cf.KronotermConfigFlow()
        flow.hass = SimpleNamespace(
            config_entries=SimpleNamespace(async_entries=lambda domain: [entry, other])
        )
        flow._get_reauth_entry = lambda: entry

        res = asyncio.run(flow.async_step_reauth_confirm({"username": "fresh", "password": "pw"}))
        self.assertEqual(res["options"], {"scan_interval_seconds": 180})

        dup = asyncio.run(flow.async_step_reauth_confirm({"username": "taken", "password": "pw"}))
        self.assertEqual(dup, {"type": "abort", "reason": "already_configured"})

        flow.reconfig_entry = entry
        res_reconf = asyncio.run(
            flow.async_step_reconfigure_cloud({"username": "fresh", "password": "pw", "cloud_type": "cloud"})
        )
        self.assertEqual(res_reconf["options"], {"scan_interval_seconds": 180})

        dup_reconf = asyncio.run(
            flow.async_step_reconfigure_cloud({"username": "taken", "password": "pw", "cloud_type": "cloud"})
        )
        self.assertEqual(dup_reconf, {"type": "abort", "reason": "already_configured"})

    def test_validate_credentials_uses_ha_session_when_hass_provided(self) -> None:
        cf, sessions = self._load_config_flow_with_stubs()
        cf.async_authenticate_cloud = AsyncMock(return_value="web")
        err, sys_type = asyncio.run(
            cf.validate_credentials({"username": "u", "password": "p"}, "cloud", hass=object())
        )
        self.assertEqual((err, sys_type), (None, "cloud"))
        self.assertEqual(len(sessions), 1)
        self.assertFalse(sessions[0][1])  # auto_cleanup=False
        self.assertTrue(sessions[0][0].detached)
        self.assertFalse(sessions[0][0].closed)

    def test_basic_auth_header_and_no_deprecated_basic_auth(self) -> None:
        fake_aiohttp = types.ModuleType("aiohttp")
        fake_aiohttp.ClientError = Exception
        fake_aiohttp.ClientTimeout = lambda total=None: total
        fake_const = types.ModuleType("kronoterm_ba_pkg.const")
        fake_const.REQUEST_TIMEOUT = 10
        pkg = types.ModuleType("kronoterm_ba_pkg")
        pkg.__path__ = [str(COMPONENT)]
        injected = {
            "aiohttp": fake_aiohttp,
            "kronoterm_ba_pkg": pkg,
            "kronoterm_ba_pkg.const": fake_const,
        }
        saved = {k: sys.modules.get(k) for k in injected}
        sys.modules.update(injected)
        try:
            spec = importlib.util.spec_from_file_location(
                "kronoterm_ba_pkg.cloud_auth", COMPONENT / "cloud_auth.py"
            )
            mod = importlib.util.module_from_spec(spec)
            assert spec.loader is not None
            spec.loader.exec_module(mod)
        finally:
            for k, v in saved.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v

        self.assertEqual(mod.basic_auth_header("user", "pass"), "Basic dXNlcjpwYXNz")
        self.assertNotIn("BasicAuth(", source("cloud_auth.py"))
        self.assertNotIn("BasicAuth(", source("coordinator.py"))

    def test_alarm_enum_and_manifest_dependencies(self) -> None:
        reg_map_mod = _load_module("register_map")
        rm = reg_map_mod.RegisterMap({"registers": []})
        self.assertEqual(rm._translate_enum_value("Alarm"), "error")

        for path in (
            COMPONENT / "translations/en.json",
            COMPONENT / "translations/de.json",
            COMPONENT / "translations/it.json",
            COMPONENT / "translations/sl.json",
        ):
            states = json.loads(path.read_text(encoding="utf-8"))["entity"]["sensor"]["error_warning"]["state"]
            self.assertIn("error", states, path.name)

        manifest = json.loads((COMPONENT / "manifest.json").read_text(encoding="utf-8"))
        for platform in ("sensor", "binary_sensor", "number", "climate", "switch", "select", "button", "text"):
            self.assertNotIn(platform, manifest["dependencies"])
        self.assertEqual(manifest["dependencies"], ["recorder"])


class IssueAndCleanupTests(unittest.TestCase):
    def test_issue_80_working_function_states_6_and_8(self) -> None:
        reg_map_mod = _load_module("register_map")
        rm = reg_map_mod.RegisterMap({"registers": []})
        self.assertEqual(rm._translate_enum_value("Zagonska procedura"), "start")
        self.assertEqual(rm._translate_enum_value("Varovanje kompresorja"), "protection")

        for fname in ("kronoterm.json", "kronoterm_tt3000.json"):
            regs = json.loads((COMPONENT / fname).read_text(encoding="utf-8"))["registers"]
            reg_2001 = next(r for r in regs if r["address"] == 2001)
            self.assertEqual(reg_2001["values"]["6"], "Zagonska procedura", fname)
            self.assertEqual(reg_2001["values"]["8"], "Varovanje kompresorja", fname)

        for rel in ("strings.json", "translations/en.json", "translations/de.json", "translations/it.json", "translations/sl.json"):
            states = json.loads((COMPONENT / rel).read_text(encoding="utf-8"))["entity"]["sensor"]["working_function"]["state"]
            self.assertIn("start", states, rel)
            self.assertIn("protection", states, rel)

    def test_issue_79_reservoir_temperature_register_gating_and_fallback(self) -> None:
        regs = json.loads((COMPONENT / "kronoterm.json").read_text(encoding="utf-8"))["registers"]
        reg_2131 = next(r for r in regs if r["address"] == 2131)
        self.assertEqual(reg_2131["name_en"], "reservoir_temperature")
        self.assertEqual(reg_2131["unit"], "x 0.1°C")

        should_create_src = function_source("sensor.py", "_should_create_sensor")
        ns = {"RegisterDefinition": Any}
        exec(should_create_src, ns)
        reg_def = SimpleNamespace(address=2131, name_en="reservoir_temperature", access="Read")
        coord_missing = SimpleNamespace(data={"main": {"ModbusReg": [{"address": 2101, "value": 38.5}]}})
        coord_present = SimpleNamespace(data={"main": {"ModbusReg": [{"address": 2131, "value": 41.2}]}})
        self.assertFalse(ns["_should_create_sensor"](coord_missing, reg_def))
        self.assertTrue(ns["_should_create_sensor"](coord_present, reg_def))

        value_utils = _load_module("value_utils")
        tree = ast.parse(source("climate.py"))
        cls_node = next(
            n for n in tree.body
            if isinstance(n, ast.ClassDef) and n.name == "KronotermModbusReservoirClimate"
        )

        class _Base:
            def __init__(self, *, entry, coordinator, current_temp_address, **kwargs):
                self.coordinator = coordinator
                self._current_temp_address = current_temp_address

            def _get_register_value(self, address):
                for reg in ((self.coordinator.data or {}).get("main") or {}).get("ModbusReg", []):
                    if reg.get("address") == address:
                        return reg.get("value")
                return None

            @property
            def native_current_temperature(self):
                return self._get_register_value(self._current_temp_address)

        cns = {
            "KronotermModbusBaseClimate": _Base,
            "ConfigEntry": Any,
            "DataUpdateCoordinator": Any,
            "is_measured_temperature_plausible": value_utils.is_measured_temperature_plausible,
        }
        exec(
            compile(ast.Module(body=[cls_node], type_ignores=[]), "climate.py", "exec", flags=__future__.annotations.compiler_flag),
            cns,
        )
        cls = cns["KronotermModbusReservoirClimate"]
        self.assertEqual(
            cls(None, SimpleNamespace(data={"main": {"ModbusReg": [{"address": 2101, "value": 35.0}, {"address": 2131, "value": 42.3}]}})).native_current_temperature,
            42.3,
        )
        self.assertEqual(
            cls(None, SimpleNamespace(data={"main": {"ModbusReg": [{"address": 2101, "value": 35.0}, {"address": 2131, "value": -60.0}]}})).native_current_temperature,
            35.0,
        )
        self.assertEqual(
            cls(None, SimpleNamespace(data={"main": {"ModbusReg": [{"address": 2101, "value": 35.0}]}})).native_current_temperature,
            35.0,
        )

    def test_issue_77_cloud_setpoint_sensor_filtering(self) -> None:
        value_utils = _load_module("value_utils")
        tree = ast.parse(source("sensor.py"))
        selected = [
            n for n in tree.body
            if isinstance(n, ast.ClassDef) and n.name in {"KronotermJsonSensor", "KronotermJsonSetpointSensor"}
        ]

        class _CoordinatorEntity:
            def __init__(self, coordinator):
                self.coordinator = coordinator

        class _SensorEntity:
            pass

        ns = {
            "CoordinatorEntity": _CoordinatorEntity,
            "SensorEntity": _SensorEntity,
            "DataUpdateCoordinator": Any,
            "SensorDeviceClass": SimpleNamespace(TEMPERATURE="temperature"),
            "SensorStateClass": SimpleNamespace(MEASUREMENT="measurement"),
            "Any": Any,
            "Dict": Dict,
            "List": List,
            "Optional": Optional,
            "DOMAIN": "kronoterm",
            "re": re,
            "is_measured_temperature_plausible": value_utils.is_measured_temperature_plausible,
        }
        exec(compile(ast.Module(body=selected, type_ignores=[]), "sensor.py", "exec"), ns)

        def make(data, op_addr=2042):
            coord = SimpleNamespace(config_entry=SimpleNamespace(entry_id="c1"), data=data)
            return ns["KronotermJsonSetpointSensor"](
                coord, {}, "loop_1_current_setpoint", "loop_1_current_setpoint",
                ["loop1", "HeatingCircleData", "circle_calc_temp"],
                mode_path=["loop1", "HeatingCircleData", "circle_mode"],
                operation_mode_address=op_addr,
            )

        self.assertEqual(
            make({"loop1": {"HeatingCircleData": {"circle_calc_temp": "44.64", "circle_mode": 2}}, "main": {"ModbusReg": [{"address": 2042, "value": 2}]}}).native_value,
            44.6,
        )
        self.assertIsNone(
            make({"loop1": {"HeatingCircleData": {"circle_calc_temp": "44.6", "circle_mode": 0}}, "main": {"ModbusReg": []}}).native_value
        )
        self.assertIsNone(
            make({"loop1": {"HeatingCircleData": {"circle_calc_temp": "44.6", "circle_mode": 2}}, "main": {"ModbusReg": [{"address": 2042, "value": 0}]}}).native_value
        )
        self.assertIsNone(
            make({"loop1": {"HeatingCircleData": {"circle_calc_temp": "500.0", "circle_mode": 2}}, "main": {"ModbusReg": []}}).native_value
        )
        self.assertIsNone(
            make({"loop1": {"HeatingCircleData": {"circle_calc_temp": "-60.0", "circle_mode": 2}}, "main": {"ModbusReg": []}}).native_value
        )

    def test_cloud_polling_skips_uninstalled_optional_pages_after_info_loaded(self) -> None:
        pages = _load_module("cloud_pages")
        main_method = class_method_source(
            "coordinator.py", "KronotermMainCoordinator", "_async_update_data"
        )
        ns = {
            "Dict": Dict,
            "Any": Any,
            "asyncio": asyncio,
            "time": SimpleNamespace(monotonic=lambda: 0.0),
            "UpdateFailed": RuntimeError,
            "OPERATING_HOURS": pages.OPERATING_HOURS,
            "raw_registers": pages.raw_registers,
            "with_page_registers": pages.with_page_registers,
            "_LOGGER": logging.getLogger(__name__),
        }
        exec(main_method, ns)
        requested = []

        async def fake_request(_method, query):
            key = next(iter(query))
            requested.append(key)
            return {"TemperaturesAndConfig": {"outside_temp": "2.0"}}

        coord = SimpleNamespace(
            _session_valid=True,
            _info_loaded=True,
            loop2_installed=True,
            loop3_installed=False,
            loop4_installed=False,
            pool_installed=False,
            api_queries_get={k: {k: "1"} for k in (
                "main", "shortcuts", "loop1", "loop2", "dhw", "reservoir",
                "loop3", "loop4", "pool", "main_settings", "system_data",
                "operating_hours",
            )},
            _request_with_retries=fake_request,
            _report_register_list=Mock(),
            _fetch_inverter_power=AsyncMock(return_value=None),
            _fetch_consumption=AsyncMock(return_value=None),
            _sync_previous_day_statistics=AsyncMock(),
            _record_update_success=Mock(),
            _record_update_error=Mock(),
            data=None,
        )
        result = asyncio.run(ns["_async_update_data"](coord))
        self.assertIn("loop2", requested)
        self.assertNotIn("loop3", requested)
        self.assertNotIn("loop4", requested)
        self.assertNotIn("pool", requested)
        self.assertIsNone(result["loop3"])
        self.assertIsNone(result["loop4"])
        self.assertIsNone(result["pool"])

        # Before _info_loaded, all optional zone pages are still fetched.
        requested.clear()
        coord._info_loaded = False
        asyncio.run(ns["_async_update_data"](coord))
        for key in ("loop2", "loop3", "loop4", "pool"):
            self.assertIn(key, requested)

    def test_entity_cleanup_matches_unique_id_suffix_and_preserves_user_disabled(self) -> None:
        updated = []

        class _Disabler:
            INTEGRATION = "integration"
            USER = "user"

        class _Registry:
            def __init__(self, entries):
                self.entities = {e.entity_id: e for e in entries}

            def async_update_entity(self, entity_id, disabled_by=None):
                updated.append((entity_id, disabled_by))
                self.entities[entity_id].disabled_by = disabled_by

        e_modbus = SimpleNamespace(entity_id="binary_sensor.lokalno_ime", config_entry_id="e1", unique_id="e1_kronoterm_main_pump_status", disabled_by=None)
        e_other = SimpleNamespace(entity_id="binary_sensor.other", config_entry_id="e2", unique_id="e2_kronoterm_main_pump_status", disabled_by=None)
        e_cloud_int = SimpleNamespace(entity_id="sensor.dnevna", config_entry_id="e1", unique_id="e1_kronoterm_daily_CompHeating", disabled_by=None)
        e_cloud_user = SimpleNamespace(entity_id="button.potrdi", config_entry_id="e1", unique_id="e1_kronoterm_acknowledge_alarm", disabled_by=_Disabler.USER)
        reg = _Registry([e_modbus, e_other, e_cloud_int, e_cloud_user])

        ha_mod = types.ModuleType("homeassistant")
        core_mod = types.ModuleType("homeassistant.core")
        core_mod.HomeAssistant = object
        helpers_mod = types.ModuleType("homeassistant.helpers")
        er_mod = types.ModuleType("homeassistant.helpers.entity_registry")
        er_mod.EntityRegistry = _Registry
        er_mod.RegistryEntryDisabler = _Disabler
        er_mod.async_get = lambda hass: reg
        er_mod.async_entries_for_config_entry = lambda r, eid: [e for e in r.entities.values() if e.config_entry_id == eid]
        const_mod = types.ModuleType("kronoterm_ec_pkg.const")
        const_mod.DOMAIN = "kronoterm"
        pkg = types.ModuleType("kronoterm_ec_pkg")
        pkg.__path__ = [str(COMPONENT)]
        injected = {
            "homeassistant": ha_mod,
            "homeassistant.core": core_mod,
            "homeassistant.helpers": helpers_mod,
            "homeassistant.helpers.entity_registry": er_mod,
            "kronoterm_ec_pkg": pkg,
            "kronoterm_ec_pkg.const": const_mod,
        }
        saved = {k: sys.modules.get(k) for k in injected}
        sys.modules.update(injected)
        try:
            spec = importlib.util.spec_from_file_location("kronoterm_ec_pkg.entity_cleanup", COMPONENT / "entity_cleanup.py")
            mod = importlib.util.module_from_spec(spec)
            assert spec.loader is not None
            spec.loader.exec_module(mod)
        finally:
            for k, v in saved.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v

        asyncio.run(mod.disable_mode_specific_entities(None, "e1", "cloud"))
        self.assertEqual(e_modbus.disabled_by, _Disabler.INTEGRATION)
        self.assertIsNone(e_other.disabled_by)

        asyncio.run(mod.disable_mode_specific_entities(None, "e1", "modbus"))
        self.assertEqual(e_cloud_int.disabled_by, _Disabler.INTEGRATION)
        self.assertEqual(e_cloud_user.disabled_by, _Disabler.INTEGRATION)

        e_cloud_user.disabled_by = _Disabler.USER
        asyncio.run(mod.enable_mode_specific_entities(None, "e1", "cloud"))
        self.assertIsNone(e_cloud_int.disabled_by)
        self.assertEqual(e_cloud_user.disabled_by, _Disabler.USER)

    def test_dead_classes_removed(self) -> None:
        self.assertNotIn("class KronotermModbusNumber", source("number.py"))
        self.assertNotIn("class KronotermModeSelect", source("select.py"))
        self.assertNotIn("class KronotermRegimeSelect", source("select.py"))
        self.assertNotIn("class KronotermCalculatedPowerFromCapacitySensor", source("sensor.py"))
        self.assertNotIn("class KronotermCalculatedCurrentPowerSensor", source("energy.py"))
        self.assertNotIn("def create_user_step_with_connection_choice", source("config_flow_modbus.py"))
        self.assertIn("def calculated_power_unique_id", source("identifiers.py"))

    def test_translation_parity_and_register_map_coverage(self) -> None:
        def flatten(d, prefix=""):
            out = {}
            for k, v in d.items():
                p = f"{prefix}.{k}" if prefix else k
                if isinstance(v, dict):
                    out.update(flatten(v, p))
                else:
                    out[p] = v
            return out

        en = json.loads((COMPONENT / "translations/en.json").read_text(encoding="utf-8"))
        en_keys = set(flatten(en))
        for rel in ("strings.json", "translations/de.json", "translations/it.json", "translations/sl.json"):
            other_keys = set(flatten(json.loads((COMPONENT / rel).read_text(encoding="utf-8"))))
            self.assertEqual(other_keys, en_keys, rel)

        en_sensors = set(en["entity"]["sensor"])
        skip_addrs = {2000, 2002, 2003, 2004, 2011, 2028, 2038, 2045, 2055, 2065, 2075, 2088}
        for fname in ("kronoterm.json", "kronoterm_tt3000.json"):
            regs = json.loads((COMPONENT / fname).read_text(encoding="utf-8"))["registers"]
            for reg in regs:
                if reg.get("disabled") or reg.get("type") == "Bitmask" or "Write" in reg.get("access", ""):
                    continue
                if reg["address"] in skip_addrs:
                    continue
                name = reg.get("name_en", "")
                if "offset" in name or "pump_status" in name:
                    continue
                self.assertIn(name, en_sensors, f"{fname}:{reg['address']}:{name}")

    def test_coordinator_and_modbus_shutdown_and_setup_cleanup(self) -> None:
        base_src = class_method_source(
            "coordinator.py", "KronotermBaseCoordinator", "async_shutdown"
        )
        modbus_src = class_method_source(
            "modbus_coordinator.py", "ModbusCoordinator", "async_shutdown"
        )
        super_calls = []

        class _SuperBase:
            async def async_shutdown(self):
                super_calls.append("base")

        base_ns = {"_SuperBase": _SuperBase}
        exec(
            "class _BaseCoord(_SuperBase):\n"
            + textwrap.indent(textwrap.dedent(base_src), "    "),
            base_ns,
        )
        _BaseCoord = base_ns["_BaseCoord"]

        open_session = SimpleNamespace(closed=False, detach=Mock())
        closed_session = SimpleNamespace(closed=True, detach=Mock())
        c_open = _BaseCoord()
        c_open.session = open_session
        asyncio.run(c_open.async_shutdown())
        open_session.detach.assert_called_once()

        c_closed = _BaseCoord()
        c_closed.session = closed_session
        asyncio.run(c_closed.async_shutdown())
        closed_session.detach.assert_not_called()
        self.assertEqual(super_calls, ["base", "base"])

        class _SuperModbus:
            async def async_shutdown(self):
                super_calls.append("modbus")

        modbus_ns = {"_SuperModbus": _SuperModbus, "_LOGGER": logging.getLogger(__name__)}
        exec(
            "class _ModbusCoord(_SuperModbus):\n"
            + textwrap.indent(textwrap.dedent(modbus_src), "    "),
            modbus_ns,
        )
        _ModbusCoord = modbus_ns["_ModbusCoord"]

        fake_client = SimpleNamespace(close=Mock())
        mc = _ModbusCoord()
        mc.client = fake_client
        mc._connected = False
        asyncio.run(mc.async_shutdown())
        fake_client.close.assert_called_once()
        self.assertEqual(super_calls[-1], "modbus")

        setup_src = function_source("__init__.py", "async_setup_entry")
        self.assertEqual(setup_src.count("async_create_clientsession(hass, auto_cleanup=False)"), 2)
        self.assertEqual(setup_src.count("await coordinator.async_shutdown()"), 2)

    def test_cloud_climate_off_hvac_mode_for_dhw_reservoir_and_pool(self) -> None:
        climate_src = source("climate.py")
        tree = ast.parse(climate_src)
        classes = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}

        class _HVACMode:
            HEAT = "heat"
            COOL = "cool"
            AUTO = "auto"
            OFF = "off"

        class _Features(IntFlag):
            TARGET_TEMPERATURE = 1
            PRESET_MODE = 2

        class _Base:
            def __init__(self, *, entry, coordinator, page=1, **kwargs):
                self.coordinator = coordinator
                self._page = page
                self._attr_hvac_modes = [_HVACMode.HEAT, _HVACMode.OFF]
                self.name = "test"
                self._supports_cooling = False

            def _get_system_regime_value(self):
                modbus_list = ((self.coordinator.data or {}).get("main") or {}).get("ModbusReg", [])
                for reg in modbus_list:
                    if reg.get("address") == 2017:
                        return int(float(reg.get("value")))
                return None

            def _map_regime_to_hvac(self, regime):
                if regime == 4:
                    return _HVACMode.OFF
                return _HVACMode.HEAT

            @property
            def hvac_mode(self):
                return self._map_regime_to_hvac(self._get_system_regime_value())

        ns = {
            "KronotermBaseClimate": _Base,
            "ClimateEntityFeature": _Features,
            "HVACMode": _HVACMode,
            "ConfigEntry": Any,
            "DataUpdateCoordinator": Any,
            "Any": Any,
            "Optional": Optional,
            "_LOGGER": logging.getLogger(__name__),
            "is_measured_temperature_plausible": lambda v: -50 <= v <= 120,
        }
        mod = ast.Module(
            body=[
                classes["KronotermJsonClimate"],
                classes["KronotermDHWCloudClimate"],
                classes["KronotermDHWClimate"],
                classes["KronotermReservoirClimate"],
                classes["KronotermPoolClimate"],
            ],
            type_ignores=[],
        )
        exec(
            compile(mod, "climate.py", "exec", flags=__future__.annotations.compiler_flag),
            ns,
        )

        # Water Cloud DHW
        dhw_cloud_on = ns["KronotermDHWCloudClimate"](None, SimpleNamespace(data={"main": {"BasicData": {"default_mode": 1}}}))
        dhw_cloud_off = ns["KronotermDHWCloudClimate"](None, SimpleNamespace(data={"main": {"BasicData": {"default_mode": 0}}}))
        self.assertEqual(dhw_cloud_on.hvac_mode, _HVACMode.HEAT)
        self.assertEqual(dhw_cloud_off.hvac_mode, _HVACMode.OFF)

        # Main Cloud DHW, Reservoir, Pool
        for cls_name, data_key in (
            ("KronotermDHWClimate", "dhw"),
            ("KronotermReservoirClimate", "reservoir"),
            ("KronotermPoolClimate", "pool"),
        ):
            ent_on = ns[cls_name](None, SimpleNamespace(data={data_key: {"HeatingCircleData": {"circle_mode": 2}}, "main": {"ModbusReg": []}}))
            ent_off = ns[cls_name](None, SimpleNamespace(data={data_key: {"HeatingCircleData": {"circle_mode": 0}}, "main": {"ModbusReg": []}}))
            self.assertEqual(ent_on.hvac_mode, _HVACMode.HEAT, cls_name)
            self.assertEqual(ent_off.hvac_mode, _HVACMode.OFF, cls_name)

        # Global regime OFF (2017 == 4) also forces OFF
        ent_regime_off = ns["KronotermDHWClimate"](
            None, SimpleNamespace(data={"dhw": {"HeatingCircleData": {"circle_mode": 2}}, "main": {"ModbusReg": [{"address": 2017, "value": 4}]}})
        )
        self.assertEqual(ent_regime_off.hvac_mode, _HVACMode.OFF)

        # Register 0 forces OFF when page mode is absent
        ent_reg_off = ns["KronotermPoolClimate"](
            None, SimpleNamespace(data={"pool": {"HeatingCircleData": {}}, "main": {"ModbusReg": [{"address": 2081, "value": 0}]}})
        )
        self.assertEqual(ent_reg_off.hvac_mode, _HVACMode.OFF)


if __name__ == "__main__":
    unittest.main()
