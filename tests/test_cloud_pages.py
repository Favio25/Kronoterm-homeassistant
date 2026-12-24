"""Verify register values read from regular Cloud pages, without Home Assistant."""

import copy
from datetime import datetime
import importlib.util
import unittest

from test_reported_issues import COMPONENT


def load_pages():
    spec = importlib.util.spec_from_file_location("cloud_pages", COMPONENT / "cloud_pages.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CLOUD_PAGES = load_pages()

# Reduced from live Cloud responses on 2026-12-24 (Hydro C 2, firmware 3.7.0).
CONFIG = {
    "working_function": 0,
    "actual_additional_source_on": 0,
    "reserve_source_on": 0,
    "alt_source_on": 0,
    "error": 0,
    "defrost_on": 0,
    "circle_1_circ_pump": 0,
    "circle_2_circ_pump": 1,
    "circle_3_circ_pump": 0,
    "circle_4_circ_pump": 0,
    "outside_temp": "3.4",
}
PAGES = {
    "main": {"result": "failure", "desc": "Napaka (Access denied!)"},
    "shortcuts": {"TemperaturesAndConfig": CONFIG},
    "system_data": {
        "TemperaturesAndConfig": CONFIG,
        "SystemData": [
            {"circle_id": 0, "circle_mode": 2},
            {"circle_id": 1, "circle_mode": 0},
            {"circle_id": 2, "circle_mode": 2},
            {"circle_id": 3, "circle_mode": 2},
            {"circle_id": 5, "circle_mode": 1},
            {"circle_id": 7},
        ],
        "CurrentFunctionData": [{
            "pv_temp": "27.0", "dv_temp": "31.1", "in_temp": "-3.6",
            "out_temp": "70.3", "heating_system_pressure": "1.3",
        }],
    },
}


def registers(data):
    return {r["address"]: r["value"] for r in CLOUD_PAGES.with_page_registers(data)["ModbusReg"]}


class CloudPagesTests(unittest.TestCase):
    def test_live_pages_work_without_register_list(self):
        self.assertFalse(CLOUD_PAGES.has_register_list(PAGES["main"]))
        self.assertEqual(registers(PAGES), {
            2001: 0, 2002: 0, 2003: 0, 2004: 0, 2006: 0, 2011: 0,
            2045: 0, 2055: 1, 2065: 0, 2075: 0,
            2042: 0, 2052: 2, 2062: 2, 2026: 1,
            2101: 27.0, 2103: 3.4, 2104: 31.1, 2105: -3.6, 2106: 70.3, 2326: 1.3,
        })

    def test_values_without_a_known_page_are_not_invented(self):
        for address in (2007, 2017, 2038, 2090, 2327, 2329, 2371, 2372):
            self.assertNotIn(address, registers(PAGES))

    def test_register_list_only_adds_values_the_pages_lack(self):
        data = copy.deepcopy(PAGES)
        data["main"] = {"result": "success", "ModbusReg": [
            {"address": 2103, "value": "9.9"}, {"address": 2371, "value": 450}]}
        before = copy.deepcopy(data)
        result = registers(data)
        self.assertEqual((result[2103], result[2371], result[2104]), (3.4, 450, 31.1))
        self.assertEqual(data, before)
        addresses = [r["address"] for r in CLOUD_PAGES.with_page_registers(data)["ModbusReg"]]
        self.assertEqual(len(addresses), len(set(addresses)))

    def test_register_list_fills_in_when_a_page_fails(self):
        data = {"main": {"ModbusReg": [{"address": 2103, "value": "9.9"}]}, "system_data": None}
        self.assertEqual(registers(data), {2103: "9.9"})

    def test_failed_or_malformed_rows_and_duplicates_are_isolated(self):
        data = {"main": {"ModbusReg": [
            None, {}, {"address": "2371", "value": 398}, {"address": 2371, "value": 0},
            {"address": 2101, "value": None},
        ]}, "system_data": {"result": "failure", "TemperaturesAndConfig": CONFIG}}
        self.assertEqual(registers(data), {2371: 398})
        data["main"]["result"] = "failure"
        self.assertEqual(registers(data), {})
        self.assertFalse(CLOUD_PAGES.has_register_list(data["main"]))

    def test_active_thermostats_only_and_pressure_sources_are_independent(self):
        data = {"loop1": {"HeatingCircleData": {"circle_KT_thermostat_active": 0,
                                                  "circle_termo_temp": "0.0"}},
                "loop2": {"HeatingCircleData": {"circle_KT_thermostat_active": "1",
                                                  "circle_termo_temp": "22.9"}},
                "main_settings": {"AdvancedSettings": {"heating_system_pressure": "1.3", "regime": 259}}}
        self.assertEqual(registers(data), {2161: 22.9, 2325: 1.3})
        data["system_data"] = {"CurrentFunctionData": [{"heating_system_pressure": "1.1"}]}
        self.assertEqual(registers(data)[2326], 1.1)
        data["system_data"]["CurrentFunctionData"][0]["heating_system_pressure"] = "-1"
        self.assertNotIn(2326, registers(data))

    def test_invalid_values_do_not_hide_good_data_or_create_false_statuses(self):
        for bad in (None, "-1", "NaN", "inf", "unknown", True, 500, "1.5"):
            data = {"system_data": {"TemperaturesAndConfig": {"error": bad, "defrost_on": bad},
                                    "SystemData": [{"circle_id": [], "circle_mode": 1}]},
                    "operating_hours": {"OperatingHours": {"heatingOnNo": 0}}}
            self.assertEqual(registers(data), {2155: 0})

    def test_modes_and_offsets_with_missing_system_data(self):
        data = {"shortcuts": {"TemperaturesAndConfig": {"working_function": 2}},
                "system_data": {"TemperaturesAndConfig": {"annual_winter_mode_on": "0"},
                                "SystemData": [{"circle_id": "4", "circle_mode": "2"}]},
                "loop4": {"HeatingCircleData": {"circle_eco_offset": -60,
                           "circle_comfort_offset": "2.5", "circle_circ_pump": 0}}}
        self.assertEqual(registers(data), {2001: 2, 2007: 0, 2072: 2, 2078: 2.5, 2075: 0})

    def test_zone_modes_fill_only_missing_system_modes(self):
        data = {"system_data": {"SystemData": [{"circle_id": 1, "circle_mode": 0}]},
                "loop1": {"HeatingCircleData": {"circle_mode": 2}},
                "loop2": {"HeatingCircleData": {"circle_mode": "1"}},
                "loop3": {"HeatingCircleData": {"circle_mode": 99}},
                "dhw": {"HeatingCircleData": {"circle_mode": 2}}}
        self.assertEqual(registers(data), {2042: 0, 2052: 1, 2026: 2})
        data["system_data"] = None
        self.assertEqual(registers(data), {2042: 2, 2052: 1, 2026: 2})

    def test_portal_time_and_measured_power_only(self):
        now = CLOUD_PAGES.portal_time({"date": "24. 12. 2026", "time": "11:25:20"})
        self.assertEqual(now, datetime(2026, 12, 24, 11, 25, 20))
        self.assertIsNone(CLOUD_PAGES.portal_time({"date": "bad", "time": None}))
        series = {"type": "hour", "x": [1438, 1498], "V29": [1941, 2001]}
        sample = CLOUD_PAGES.inverter_sample
        self.assertEqual(sample({"trend_data": series}, now), 2001)
        self.assertEqual(sample({"trend_data": {**series, "V29": [42, 0]}}, now), 0)
        for change in ({"type": "day"}, {"x": []}, {"x": [1498]}, {"x": [0, 60]},
                       {"V29": [2, None]}, {"V29": [1, -1]}, {"x": [1, 3500]}):
            self.assertIsNone(sample({"trend_data": {**series, **change}}, now))
        self.assertIsNone(sample({"result": "failure", "trend_data": series}, now))

    def test_disconnected_sensors_and_bad_values_are_ignored(self):
        for bad in ("-60.0", "-59.9", "", None, "unknown", "nan", "inf", 500, True):
            data = copy.deepcopy(PAGES)
            data["system_data"]["TemperaturesAndConfig"]["outside_temp"] = bad
            data["system_data"]["CurrentFunctionData"][0]["dv_temp"] = bad
            with self.subTest(bad=bad):
                self.assertNotIn(2103, registers(data))
                self.assertNotIn(2104, registers(data))

    def test_failed_pages_do_not_raise(self):
        for data in ({}, {"main": None}, {"main": None, "system_data": None, "shortcuts": None},
                     {"system_data": {"SystemData": None, "CurrentFunctionData": []}},
                     {"system_data": {"SystemData": [None], "CurrentFunctionData": [None]}}):
            with self.subTest(data=data):
                self.assertEqual(registers(data), {})

    def test_status_block_falls_back_to_another_page(self):
        data = {"main": None, "system_data": None, "shortcuts": PAGES["shortcuts"]}
        self.assertEqual(registers(data)[2103], 3.4)

    def test_offsets_are_used_when_the_page_reports_them(self):
        data = {"loop2": {"HeatingCircleData": {
            "circle_eco_offset": "-1.5", "circle_comfort_offset": "0.0"}}}
        self.assertEqual(registers(data), {2057: -1.5, 2058: 0.0})

    def test_coordinator_reads_the_pages_first(self):
        source = (COMPONENT / "coordinator.py").read_text(encoding="utf-8")
        self.assertIn('data["main"] = with_page_registers(data)', source)


if __name__ == "__main__":
    unittest.main()
