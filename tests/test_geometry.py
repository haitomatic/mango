"""Run the exact standalone model shipped with a generated project."""

import json
import math
import runpy
import shutil
import tempfile
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "src/mango/geometry.py"


class GeometryTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        (self.root / "extras").mkdir()
        model = self.root / "model.py"
        shutil.copyfile(SOURCE, model)
        self.module = runpy.run_path(str(model))

    def build(self, geometry, **params):
        self.module["validate"](geometry, params, set(geometry))
        (self.root / "extras/geometry.json").write_text(json.dumps(geometry), encoding="utf-8")
        return self.module["build"](params)

    def test_prompt_example_is_parametric(self):
        example = (
            SOURCE.with_suffix(".md").read_text(encoding="utf-8").split("```json")[1].split("```")[0]
        )
        geometry = json.loads(example)
        for width in [86, 100]:
            part = self.build(geometry, width=width)["base"]
            expected = (width * 65 - (4 - math.pi) * 4**2 - math.pi * 2**2) * 3
            self.assertAlmostEqual(part.volume, expected)
            self.assertAlmostEqual(part.bounding_box().min.Z, 0)
            self.assertEqual(tuple(round(255 * x) for x in tuple(part.color)[:3]), (255, 171, 36))

    def test_wheel_axis_and_mirrored_position(self):
        geometry = {
            side: {
                "steps": [
                    {
                        "shape": "cylinder",
                        "radius": 15,
                        "height": 6,
                        "rotate": [0, 90, 90],
                        "at": [2, offset, 15],
                    }
                ]
            }
            for side, offset in [("front", "$offset"), ("back", "-$offset")]
        }
        parts = self.build(geometry, offset=40)
        for key, y in [("front", 40), ("back", -40)]:
            box = parts[key].bounding_box()
            self.assertAlmostEqual(box.size.Y, 6)
            self.assertAlmostEqual(box.size.X, 30)
            self.assertAlmostEqual(box.center().Y, y)
            self.assertAlmostEqual(box.min.Z, 0)

    def test_union(self):
        geometry = {
            "foot": {
                "steps": [
                    {"shape": "cone", "bottom_radius": 4, "top_radius": 2, "height": 8},
                    {"shape": "sphere", "radius": 2, "at": [0, 0, 4]},
                ]
            }
        }
        solid = self.build(geometry)["foot"]
        self.assertTrue(solid.is_valid)
        self.assertEqual(len(solid.solids()), 1)
        self.assertAlmostEqual(solid.bounding_box().size.Z, 10)

    def test_bad_recipes(self):
        validate = self.module["validate"]
        good = {"shape": "sphere", "radius": 2}
        for step in (
            None,
            {},
            {**good, "op": "cut"},
            {**good, "width": 1},
            {**good, "shape": []},
            {**good, "rotate": [1, 2]},
            {**good, "at": [0, None, 0]},
            {"shape": "cone", "bottom_radius": 1, "top_radius": 1, "height": 1},
            {"shape": "box", "size": [4, 2, 6], "corner_radius": 1},
        ):
            with self.subTest(step=step), self.assertRaisesRegex(ValueError, r"ball\.steps\[0\]"):
                validate({"ball": {"steps": [step]}}, {}, {"ball"})
        for radius in (True, 0, -1, float("inf"), float("nan"), 10**400, "$missing", "1+2", "$r/2"):
            with self.subTest(radius=radius), self.assertRaises(ValueError):
                validate({"ball": {"steps": [{**good, "radius": radius}]}}, {"r": 2}, {"ball"})
        with self.assertRaisesRegex(ValueError, "Missing"):
            validate({"ball": {"steps": [good]}}, {}, {"other"})
        with self.assertRaisesRegex(ValueError, "256"):
            validate({"ball": {"steps": [good] * 257}}, {}, {"ball"})

    def test_ineffective_operations(self):
        box = {"shape": "box", "size": [2, 2, 2]}
        for op in ["add", "cut"]:
            with self.subTest(op=op), self.assertRaisesRegex(ValueError, r"base\.steps\[1\]"):
                self.build({"base": {"steps": [box, {**box, "op": op, "at": [15, 0, 0]}]}})
