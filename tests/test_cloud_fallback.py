"""Verify register values rebuilt from regular Cloud pages, without Home Assistant."""

import copy
import importlib.util
import unittest

from test_reported_issues import COMPONENT


def load_fallback():
    spec = importlib.util.spec_from_file_location("cloud_fallback", COMPONENT / "cloud_fallback.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


FALLBACK = load_fallback()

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
    # The register page answers with only these two fields; the text is made up.
    "main": {"result": "error", "desc": "example"},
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
    return {r["address"]: r["value"] for r in FALLBACK.with_page_fallback(data)["ModbusReg"]}


class CloudFallbackTests(unittest.TestCase):
    def test_live_pages_replace_missing_register_list(self):
        self.assertFalse(FALLBACK.has_register_list(PAGES["main"]))
        self.assertEqual(registers(PAGES), {
            2001: 0, 2002: 0, 2003: 0, 2004: 0, 2006: 0, 2011: 0,
            2045: 0, 2055: 1, 2065: 0, 2075: 0,
            2042: 0, 2052: 2, 2062: 2, 2026: 1,
            2101: 27.0, 2103: 3.4, 2104: 31.1, 2105: -3.6, 2106: 70.3, 2326: 1.3,
        })

    def test_values_without_a_known_page_are_not_invented(self):
        for address in (2007, 2017, 2038, 2090, 2327, 2329, 2371, 2372):
            self.assertNotIn(address, registers(PAGES))

    def test_delivered_registers_win_and_are_not_modified(self):
        data = copy.deepcopy(PAGES)
        data["main"] = {"result": "success", "ModbusReg": [
            {"address": 2103, "value": "9.9"}, {"address": 2371, "value": 450}]}
        before = copy.deepcopy(data)
        result = registers(data)
        self.assertEqual((result[2103], result[2371], result[2104]), ("9.9", 450, 31.1))
        self.assertEqual(data, before)
        addresses = [r["address"] for r in FALLBACK.with_page_fallback(data)["ModbusReg"]]
        self.assertEqual(len(addresses), len(set(addresses)))

    def test_disconnected_sensors_and_bad_values_are_ignored(self):
        for bad in ("-60.0", "-59.9", "", None, "unknown"):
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

    def test_coordinator_applies_the_fallback(self):
        source = (COMPONENT / "coordinator.py").read_text(encoding="utf-8")
        self.assertIn('data["main"] = with_page_fallback(data)', source)


if __name__ == "__main__":
    unittest.main()
