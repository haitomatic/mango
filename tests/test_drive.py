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


class MotorChangeTests(unittest.TestCase):
    def setUp(self):
        import hashlib
        from mango import reference_drive
        from mango.doodle_jobs import Doodle
        from mango.jobs import Command

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        models = {key: key.encode() for key in ("motor", "driver", "regulator")}

        def fixture(number="5133", *, board="2130"):
            data = catalog(number, board=board)
            for role, content in models.items():
                data[role]["step_sha256"] = hashlib.sha256(content).hexdigest()
            if board == "2135":
                data["driver"]["step_sha256"] = hashlib.sha256(b"smaller").hexdigest()
            return data

        self.enterContext(patch.object(reference_drive, "driver", side_effect=lambda n: fixture(board=n)["driver"]))
        self.enterContext(patch.object(reference_drive, "catalog", side_effect=fixture))
        self.enterContext(patch.object(reference_drive, "load_models", return_value=models))
        self.project = workflow.demo(root / "drive", cad_dir=root, power=True)
        workflow.write_session(self.project, {**workflow.session(self.project), "phase": "done"})
        self.adapter = Doodle()
        self.command = Command("project", "first", "revise", "5135", "base")

    def read(self, name):
        return json.loads((self.project / name).read_text(encoding="utf-8"))

    def test_driver_change_recovers_geometry_and_rewires_without_changing_goal(self):
        from dataclasses import replace
        from mango import reference_drive
        from mango.jobs import Conflict

        before = self.read("plan.json")
        with self.assertRaisesRegex(ValueError, "does not fit slot driver"):
            reference_drive.placement({**catalog(board="2135")["driver"], "step_mm": [13, 18, 3]})
        from test_interfaces import record_base

        command = replace(self.command, part="driver", prompt="2135", base=record_base(self.project))
        cache = self.project.parent / "boards" / "driver-2135.step"
        cache.parent.mkdir()
        cache.write_bytes(b"incorrect revision")
        with self.assertRaisesRegex(Conflict, "unavailable"):
            self.adapter.validate(self.project, command)
        cache.write_bytes(b"smaller")
        self.adapter.validate(self.project, command)
        state = self.adapter.prepare(self.project, command)
        workflow.write_session(self.project, state)
        # Interrupted after switching geometry, before updating the plan and wiring.
        (self.project / "extras/driver.step").write_bytes(b"smaller")
        reference_drive.apply_change(self.project, state)
        reference_drive.apply_change(self.project, state)
        after = self.read("plan.json")
        for key in ("requirements", "motion"):
            self.assertEqual(after[key], before[key])
        self.assertEqual(after["parameters"]["driver_x"], 24.27)
        self.assertEqual(after["parameters"]["driver_y"], 15.27)
        records = self.read("components.json")["components"]
        instances = {part: item for item in records for part in item.get("parts", [])}
        nets = self.read("extras/netlist.json")
        check = skill_module("electronics").check_connections
        self.assertEqual(check(nets, instances).status, "pass")
        self.assertIn(["controller.GP2", "driver.APHASE"], nets["nets"].values())
        nets["nets"]["encoder_supply"].remove("driver.MODE")
        self.assertEqual(check(nets, instances).status, "fail")

    def test_motor_change_and_recovery(self):
        from mango import reference_drive

        before = self.read("plan.json")
        wiring = self.read("extras/netlist.json")
        self.adapter.validate(self.project, self.command)
        state = self.adapter.prepare(self.project, self.command)
        workflow.write_session(self.project, state)
        # A stopped publication has switched only the plan. The next attempt must converge.
        files = reference_drive.inputs("5135", True)
        workflow.write(self.project / "plan.json", files["plan.json"])
        reference_drive.apply_change(self.project, state)
        reference_drive.apply_change(self.project, state)
        plan = self.read("plan.json")
        self.assertEqual(before["motion"]["target"], plan["motion"]["target"])
        self.assertEqual(plan["parameters"]["counts_per_rev"], 617.4)
        self.assertEqual([c["counts"]["left_drive"] for c in plan["motion"]["commands"]], [246, -401] * 4)
        self.assertEqual([p["name"] for p in plan["parts"] if p["id"].endswith("_motor")],
                         ["Left Pololu 5135", "Right Pololu 5135"])
        netlist = self.read("extras/netlist.json")
        self.assertEqual(netlist["nets"], wiring["nets"])
        self.assertEqual(netlist["motor"], "5135")
        with patch.dict("sys.modules", {"plan": skill_module("plan")}):
            records = skill_module("components").validate(self.read("components.json"), plan)
        electrical = skill_module("electronics")
        with self.assertRaisesRegex(ValueError, "requires 5133"):
            electrical.analyze(wiring, records, plan)
        with patch.dict("sys.modules", {"power": skill_module("power")}):
            report = electrical.analyze(netlist, records, plan)
        self.assertTrue(report["sources"]["encoder"].endswith("/5135"))
        self.assertEqual(report["motor_budget"]["stall_pair_a"], 1.34)
        bill = skill_module("costing").from_source(self.project)
        row = next(item for item in bill["lines"] if item["id"] == "drive_motor")
        self.assertEqual((row["part_number"], row["quantity"]), ("5135", 2))
        self.assertIsNone(row["quote"])

    def test_changed_inputs_are_never_overwritten(self):
        from mango.jobs import Conflict

        for name in ("extras/motor.step", "extras/netlist.json", "model.py", "plan.json"):
            path = self.project / name
            original = path.read_bytes()
            path.write_bytes(b"changed")
            with self.assertRaises(Conflict):
                self.adapter.validate(self.project, self.command)
            self.assertEqual(path.read_bytes(), b"changed")
            path.write_bytes(original)

    def test_unknown_motor_and_reselecting_current_are_rejected(self):
        from dataclasses import replace
        from mango.jobs import Conflict

        for number in ("5133", "5134", "../5135"):
            with self.assertRaises(Conflict):
                self.adapter.validate(self.project, replace(self.command, prompt=number))
