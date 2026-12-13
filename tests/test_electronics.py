"""Exercise the shipped reference design without downloading or building vendor CAD."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

from mango import skill_module, workflow

electrical = skill_module("electronics")


class ElectricalTests(unittest.TestCase):
    def setUp(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch("mango.reference_drive.load_models", return_value={"motor": b"stub"}):
                root = workflow.demo(Path(directory) / "robot", cad_dir=Path(directory))

            def read(name):
                return json.loads((root / name).read_text(encoding="utf-8"))

            self.plan = read("plan.json")
            self.data = read("extras/netlist.json")
            self.nets = self.data["nets"]
            self.records = read("components.json")
        self.items = {r["id"]: r.get("properties") for r in self.records["components"]}

    def analyze(self):
        with patch.dict("sys.modules", {"plan": skill_module("plan")}):
            validated = skill_module("components").validate(self.records, self.plan)
        result = electrical.analyze(self.data, validated, self.plan)
        self.rows = {r["id"].removeprefix("electrical_"): r for r in result["checks"]}
        return result["motor_budget"]

    def test_current_and_open_supplies(self):
        budget = self.analyze()
        self.assertEqual(budget["stall_pair_a"], 1.34)
        self.assertEqual(budget["no_load_pair_a"], 0.14)
        self.assertIsNone(budget["total_pack_a"])
        self.assertEqual(self.rows["channel"]["status"], "pass")
        self.assertEqual(self.rows["connections"]["status"], "pass")
        for key in ("capacity", "motor_supply", "system_supply", "load"):
            self.assertEqual(self.rows[key]["status"], "manual")

    def test_pin_conflict_identifies_both_nets(self):
        self.nets["right_control_1"][0] = "controller.GP2"
        self.analyze()
        issue = self.rows["connections"]
        self.assertEqual(issue["requirement"], "R2")
        self.assertEqual(issue["status"], "fail")
        for name in ("controller.GP2", "left_control_1", "right_control_1"):
            self.assertIn(name, issue["detail"])

    def test_gpio_remap_and_svg_agree(self):
        left, right = self.nets["left_control_1"], self.nets["right_control_1"]
        left[0], right[0] = right[0], left[0]
        self.analyze()
        self.assertEqual(self.rows["connections"]["status"], "pass")
        drawing = ElementTree.fromstring(electrical.schematic(self.nets))
        text = list(drawing.itertext())
        self.assertEqual(text[text.index("left_control_1") + 1], "controller.GP4")

    def test_missing_return_and_wrong_channel(self):
        self.nets["return"].remove("left_motor.GND")
        self.nets["right_winding_1"][0] = "driver.AOUT1"
        self.analyze()
        self.assertEqual(self.rows["connections"]["status"], "fail")
        self.assertIn("left_motor.GND", self.rows["connections"]["detail"])
        self.assertIn("right_winding_1", self.rows["connections"]["detail"])

    def test_voltage_and_capacity_are_independent(self):
        self.records["sources"].append(
            {
                "id": "fixture",
                "kind": "measurement",
                "date": "2026-12-13",
                "method": "Synthetic test values",
            }
        )
        pack = self.items["battery_pack"]
        pack["voltage"] = {"value": 6000, "unit": "mV", "source": "fixture"}
        pack["continuous_current"] = {"value": 800, "unit": "mA", "source": "fixture"}
        self.nets["motor_supply"].append(self.nets["system_supply"].pop())
        self.analyze()
        self.assertEqual(self.rows["motor_supply"]["status"], "pass")
        self.assertEqual(self.rows["system_supply"]["status"], "fail")
        self.assertEqual(self.rows["capacity"]["status"], "fail")
        self.assertEqual(self.rows["channel"]["status"], "pass")
        pack["voltage"]["value"] = 12000
        self.analyze()
        self.assertEqual(self.rows["motor_supply"]["status"], "fail")

    def test_bad_logic_and_missing_source(self):
        self.items["controller"]["logic_voltage"]["value"] = 5
        self.nets["motor_supply"].remove("battery.VOUT")
        self.analyze()
        self.assertEqual(self.rows["logic"]["status"], "fail")
        self.assertEqual(self.rows["motor_supply"]["status"], "manual")

    def test_rejects_future_schema(self):
        self.data["format_version"] = 2
        with self.assertRaisesRegex(ValueError, "format 1"):
            self.analyze()
