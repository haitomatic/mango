"""Software-only boost calculations and Doodle Power integration without vendor files."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mango import skill_module, workflow

power = skill_module("power")
electronics = skill_module("electronics")


class PowerTests(unittest.TestCase):
    def setUp(self):
        with tempfile.TemporaryDirectory() as folder:
            models = dict.fromkeys(("motor", "driver", "regulator"), b"stub")
            with patch("mango.reference_drive.load_models", return_value=models):
                root = workflow.demo(Path(folder) / "study", cad_dir=Path(folder), power=True)

            def load(name):
                return json.loads((root / name).read_text(encoding="utf-8"))

            self.plan = load("plan.json")
            self.data = load("extras/netlist.json")
            self.records = load("components.json")
        self.props = {r["id"]: r.get("properties") for r in self.records["components"]}

    def analyze(self):
        with patch.dict("sys.modules", {"plan": skill_module("plan"), "power": power}):
            skill_module("plan").validate(self.plan)
            records = skill_module("components").validate(self.records, self.plan)
            result = electronics.analyze(self.data, records, self.plan)
        self.status = {r["id"]: r["status"] for r in result["checks"]}
        return result["power_study"]

    def test_sweep_matches_power_balance(self):
        report = self.analyze()
        self.assertEqual(report["rail_v"], [5.76, 6.24])
        self.assertEqual(report["pack_rating_a"], 24)
        partial = report["cases"]["partial_load"]
        self.assertEqual(partial["rail_a"], 0.5)
        self.assertAlmostEqual(partial["pack_a"][1], 0.1 + 6.24 * 0.5 / (3.3 * 0.9), places=6)
        self.assertAlmostEqual(partial["conversion_loss_w"][0], 5.76 * 0.5 * (1 / 0.95 - 1), places=6)
        self.assertEqual(self.status["electrical_connections"], "pass")
        self.assertEqual(self.status["electrical_motor_supply"], "pass")
        self.assertEqual(self.status["electrical_capacity"], "manual")
        self.assertIn("0.822–1.151", "\n".join(power.summary(report)))

    def test_wrong_rail_and_pack_overload(self):
        self.props["battery_pack"]["continuous_current"]["value"] = 2
        self.props["boost"]["voltage"]["tolerance"] = 5
        self.analyze()
        self.assertEqual(self.status["electrical_motor_supply"], "fail")
        self.assertEqual(self.status["electrical_capacity"], "fail")

    def test_regulator_bypass_and_undervoltage(self):
        self.data["nets"]["motor_supply"][0] = "battery.VOUT"
        self.data["scenario"]["low_v"] = 2.6
        self.analyze()
        self.assertEqual(self.status["electrical_connections"], "fail")
        self.assertEqual(self.status["electrical_sweep"], "fail")

    def test_missing_evidence_stays_open(self):
        self.props["boost"]["voltage"] = None
        report = self.analyze()
        self.assertFalse(report["cases"])
        self.assertEqual(self.status["electrical_motor_supply"], "manual")

    def test_invalid_scenarios(self):
        for bad in [True, float("nan"), -0.01, 1.01]:
            self.data["scenario"]["load_fraction"] = bad
            with self.assertRaises(ValueError):
                self.analyze()

    def test_independent_converter(self):
        converter = power.Boost(5, 0, (0.8, 0.8))
        result = converter.envelope((2.5, 2.5), 1, 0.2)
        self.assertEqual(result["pack_a"], [2.7, 2.7])
        self.assertEqual(result["conversion_loss_w"], [1.25, 1.25])
