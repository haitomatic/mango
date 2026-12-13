import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from mango import DOODLE, skill_module, workflow
from mango.drive import catalog, compare


class DriveTests(unittest.TestCase):
    def test_doodle_contradictions(self):
        slots = dict.fromkeys(("left_motor", "right_motor"), (36, 12, 10))
        report = compare(catalog(), slots, dict.fromkeys(slots, 360))
        self.assertAlmostEqual(report["combined_stall_a_estimate"], 1.34)
        self.assertAlmostEqual(report["estimated_counts_per_output_rev"], 358.32)
        for key in slots:
            self.assertFalse(report["checks"]["fit_" + key])
            self.assertFalse(report["checks"]["encoder_" + key])

    def test_missing_encoder_is_open_and_channels_are_independent(self):
        slots = dict.fromkeys(("a", "b", "c"), (14, 15, 42))
        checks = compare(catalog(), slots, {"a": 358.32})["checks"]
        self.assertTrue(checks["fit_a"])
        self.assertTrue(checks["encoder_a"])
        self.assertIsNone(checks["encoder_b"])
        self.assertFalse(checks["channel_count"])

    def test_variant_keeps_target_and_splits_controller_from_driver(self):
        original = json.loads((DOODLE / "plan.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as folder:
            models = {"motor": b"motor", "driver": b"driver"}
            with patch("mango.reference_drive.load_models", return_value=models):
                path = workflow.demo(Path(folder) / "study", cad_dir=Path(folder))
            plan = json.loads((path / "plan.json").read_text(encoding="utf-8"))
            data = json.loads((path / "components.json").read_text(encoding="utf-8"))
            for role, model in models.items():
                self.assertEqual((path / "extras" / f"{role}.step").read_bytes(), model)
        skill_module("plan").validate(plan)
        with patch.dict("sys.modules", {"plan": skill_module("plan")}):
            skill_module("components").validate(data, plan)
        self.assertEqual(original["motion"]["target"], plan["motion"]["target"])
        self.assertEqual(original["parameters"]["track"], 92)
        self.assertEqual(plan["parameters"]["counts_per_rev"], 358.32)
        self.assertEqual([c["counts"]["left_drive"] for c in plan["motion"]["commands"]], [143, -233] * 4)
        records = {r["id"]: r for r in data["components"]}
        self.assertEqual(records["controller"]["parts"], ["controller"])
        self.assertEqual(records["motor_driver"]["parts"], ["driver"])
        self.assertEqual(records["drive_motor"]["status"], "proposed")

    def test_unrecognized_model_leaves_no_project(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with ZipFile(root / "motors.zip", "w") as archive:
                archive.writestr(catalog()["motor"]["member"], b"unrecognized revision")
            with self.assertRaisesRegex(ValueError, "Unexpected STEP"):
                workflow.demo(root / "study", cad_dir=root)
            self.assertFalse((root / "study").exists())
