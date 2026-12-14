"""Analytic checks for the optional Doodle Power duty cycle, no CAD or network."""

import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

from mango import SKILL, workflow

sys.path.append(str(SKILL / "scripts"))
import components
import electronics
import energy
import simulate


class EnergyTests(unittest.TestCase):
    def setUp(self):
        with tempfile.TemporaryDirectory() as folder:
            models = dict.fromkeys(("motor", "driver", "regulator"), b"stub")
            with patch("mango.reference_drive.load_models", return_value=models):
                root = workflow.demo(Path(folder) / "robot", cad_dir=Path(folder), power=True)

            def read(name):
                return json.loads((root / name).read_text(encoding="utf-8"))

            self.plan = read("plan.json")
            self.linked = read("extras/motion-load.json")
            self.load = dict(self.linked, format_version=1, mass_kg=0.15, yaw_radius_m=0.04)
            del self.load["inertia_source"]
            self.records = components.validate(read("components.json"), self.plan)
            self.electrical = electronics.analyze(read("extras/netlist.json"), self.records, self.plan)

    def run_cycle(self):
        self.replay = simulate.Replay(simulate.motion(self.plan))
        return energy.analyze(self.load, self.replay, self.records, self.electrical)

    def test_balance_load(self):
        args = simulate.Replay(simulate.motion(self.plan)), self.records, self.electrical
        balance = dict(total_g=149.5, yaw_radius_m=0.034, missing=[])
        result, _ = energy.analyze(self.linked, *args, balance=balance)
        self.assertEqual(result["assumptions"]["mass_kg"], 0.1495)
        self.assertEqual(result["assumptions"]["yaw_radius_m"], 0.034)
        with self.assertRaisesRegex(ValueError, "complete balance"):
            energy.analyze(self.linked, *args, balance=dict(balance, missing=["driver"]))
        with self.assertRaisesRegex(ValueError, "without explicit"):
            energy.analyze(dict(self.linked, mass_kg=0.15), *args, balance=balance)

    def test_preserves_wheel_displacement_and_pivot(self):
        report, rows = self.run_cycle()
        self.assertEqual(len(rows), 24)
        self.assertAlmostEqual(report["motor"]["stall_nm"], 0.33 * 0.0980665)
        for i, segment in enumerate(self.replay.segments):
            steps = [row for row in rows if row["segment"] == i]
            self.assertAlmostEqual(sum(row["duration_s"] for row in steps), segment.end - segment.start)
            for side in ("left", "right"):
                turns = sum(row[f"{side}_rpm"] * row["duration_s"] / 60 for row in steps)
                expected = -segment.rates[f"{side}_axle"] * (segment.end - segment.start) / math.tau
                self.assertAlmostEqual(turns, expected)
        self.assertLess(rows[3]["left_rpm"], 0)
        self.assertAlmostEqual(rows[3]["left_torque_nm"], -rows[3]["right_torque_nm"])
        self.assertAlmostEqual(rows[1]["left_torque_nm"], 0.15 * 9.80665 * 0.03 * 0.02 / 2)
        ElementTree.fromstring(energy.chart(report, rows))

    def test_idle_and_runtime_balance(self):
        for cmd in self.plan["motion"]["commands"]:
            cmd["start_s"] += 1
        report, rows = self.run_cycle()
        self.assertEqual(rows[0]["phase"], "idle")
        self.assertEqual(rows[0]["rail_w"], 0)
        self.assertAlmostEqual(rows[0]["pack_max_a"], 0.1)
        watts_seconds = sum(row["duration_s"] * (row["rail_w"] / 0.9 + 0.37) for row in rows)
        self.assertAlmostEqual(report["energy_wh"][1], watts_seconds / 3600)
        self.assertAlmostEqual(report["repeat_runtime_h"][0], 0.8 * 3.7 * 0.8 * 9 / watts_seconds)

    def test_short_move_triangular_profile(self):
        self.load["ramp_s"] = 2
        _, rows = self.run_cycle()
        self.assertEqual(len(rows), 16)
        self.assertAlmostEqual(rows[0]["duration_s"], 0.5)

    def test_missing_rating_blocks_runtime(self):
        motor = next(item for item in self.records["components"] if item["id"] == "drive_motor")
        motor["properties"]["stall_torque"] = None
        report, rows = self.run_cycle()
        self.assertFalse(rows)
        self.assertIsNone(report["repeat_runtime_h"])
        self.assertIn("stall_torque", report["reason"])

    def test_excess_speed_yields_no_runtime(self):
        self.plan["motion"]["commands"][0]["duration_s"] = 0.01
        report, _ = self.run_cycle()
        self.assertGreater(report["peak_duty"], 1)
        self.assertIsNone(report["repeat_runtime_h"])

    def test_invalid_load_rejected(self):
        for key, bad in (
            ("ramp_s", 0),
            ("mass_kg", False),
            ("usable_fraction", 1.2),
            ("rolling_coefficient", float("nan")),
        ):
            with self.assertRaises(ValueError):
                energy.Load.read({**self.load, key: bad})
