import unittest
from types import SimpleNamespace

from build123d import Box, Pos

from mango import skill_module

balance = skill_module("balance")


class BalanceTests(unittest.TestCase):
    def test_support_margin_and_winding_order(self):
        triangle = [(-20, 0), (20, 0), (0, -20)]
        self.assertEqual(balance.margin((0, -3), triangle), 3)
        self.assertEqual(balance.margin((0, 2), triangle[::-1]), -2)
        self.assertEqual(balance.margin((0, 0), triangle), 0)
        with self.assertRaises(ValueError):
            balance.margin((0, 0), [(1, 0), (2, 0), (3, 0)])

    def test_offset_uniform_box(self):
        replay = SimpleNamespace(
            centre=(0, 0, 0),
            spec={
                "drive": {"left": "l", "right": "r"},
                "joints": {"l": {"origin": [-20, 0, 5]}, "r": {"origin": [20, 0, 5]}},
                "contacts": {"glide": {"at": [0, -20, 0]}},
            },
        )
        parts = {"deck": Pos(2, -3, 10) * Box(10, 20, 2)}
        records = {"components": []}
        config = {"format_version": 1, "estimated_g": {}, "extras_g": 10}
        self.assertEqual(balance.analyze(config, parts, records, replay)["missing"], ["deck"])
        config["estimated_g"]["deck"] = 100
        report = balance.analyze(config, parts, records, replay)
        self.assertAlmostEqual(report["inertia_kg_m2"], (100 * 500 / 12 + 110 * 13) * 1e-9)
        self.assertAlmostEqual(report["margin_mm"], 3)
        self.assertAlmostEqual(report["margin_lower_mm"], -7)
        self.assertLess(report["inertia_bounds_kg_m2"][0], report["inertia_kg_m2"])
        self.assertGreater(report["inertia_bounds_kg_m2"][1], report["inertia_kg_m2"])
        records["components"].append(
            {
                "parts": ["deck"],
                "properties": {
                    "mass": {"value": 90, "source": "scale", "evidence": "measurement", "tolerance": 0}
                },
            }
        )
        self.assertEqual(balance.analyze(config, parts, records, replay)["total_g"], 100)
