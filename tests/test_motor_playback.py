"""Studio reads saved world samples and never runs the motor solver on playback."""
import csv
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mango import skill_module, motor_playback, playback, reference_drive, studio, verification
from test_control import fake_project
from test_plant import BALANCE
from test_web_studio import recorded


def digest(data):
    return hashlib.sha256(data).hexdigest()


class MotorPlaybackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        project, _ = fake_project(Path(directory.name), reference_drive.inputs("5133", True),
                                  run_files={"balance.json": json.dumps(BALANCE)})
        cls.folder = project / "runs/001"
        (cls.folder / "manifest.json").unlink()
        cls.plan = json.loads((cls.folder / "source/plan.json").read_bytes())
        for name, data in recorded(cls.plan).items():
            (cls.folder / name).write_bytes(data)
        with patch("mango.firmware_build.host_compiler", return_value=None):
            verification.stage(cls.folder)
        cls.hashes = {p.relative_to(cls.folder).as_posix(): digest(p.read_bytes())
                      for p in cls.folder.rglob("*") if p.is_file()}
        cls.world = motor_playback.ROOT + motor_playback.WORLD

    def test_nominal_reuses_saved_pose_wheels_and_clock(self):
        with patch("mango.plant.study", side_effect=AssertionError("Must read saved samples")):
            result = studio.motion(self.folder, self.hashes)
        model = result["motor"]
        trace = model["trace"]
        self.assertEqual(model["placement"]["status"], "checked")
        self.assertEqual(model["marks"], [])
        self.assertEqual(set(trace), set(result["trace"]))
        self.assertEqual(trace["time_s"][41], .41)
        self.assertEqual(model["duration_s"], trace["time_s"][-1])
        self.assertNotEqual(model["duration_s"], result["duration_s"])
        with (self.folder / self.world).open() as stream:
            sample = list(csv.DictReader(stream))[41]
        for name in ("x_mm", "y_mm", "heading_deg", "tool_x_mm", "tool_y_mm"):
            self.assertEqual(trace[name][41], float(sample[name]))
        drive = skill_module("plan").motion(self.plan)["actuators"]["left_drive"]
        self.assertAlmostEqual(trace["left_axle_deg"][41],
                               -360 * float(sample["left_drive.position"]) / drive["counts_per_rev"])
        self.assertAlmostEqual(trace["path_error_mm"][-1], abs(trace["tool_x_mm"][-1]), places=3)

    def test_faults_stop_at_the_reported_tick_and_highlight_the_driven_wheel(self):
        model = studio.motion(self.folder, self.hashes)["motor"]
        report = json.loads((self.folder / motor_playback.REPORT).read_bytes())
        cases = {c["name"]: c for c in report["closed_loop"]["cases"]}
        reverse, jam, missed = model["tests"]
        for name, test in (("reversed", reverse), ("blocked", jam)):
            mark, = test["marks"]
            self.assertEqual(mark["kind"], "test")
            self.assertEqual(mark["parts"], ["left_wheel"])
            self.assertEqual(mark["at_s"], cases[name]["fault_s"])
            self.assertIn(mark["at_s"], test["trace"]["time_s"])
        mark, = missed["marks"]
        self.assertEqual(mark["parts"], ["marker"])
        self.assertEqual(mark["kind"], "test")
        at = mark["at_s"]
        self.assertAlmostEqual(at, cases["missed"]["departure"]["time_s"])
        index = missed["trace"]["time_s"].index(at)
        errors = missed["trace"]["path_error_mm"]
        limit = cases["missed"]["shape"]["tolerance_mm"]
        self.assertGreater(errors[index], limit)
        self.assertLessEqual(max(errors[:index]), limit)
        self.assertEqual(model["marks"], [])

    def test_failed_case_is_not_an_expected_stop(self):
        report = json.loads((self.folder / motor_playback.REPORT).read_bytes())
        jam = next(c for c in report["closed_loop"]["cases"] if c["name"] == "blocked")
        jam["result"] = "fail"

        def read(name):
            return json.dumps(report).encode() if name == motor_playback.REPORT else (self.folder / name).read_bytes()

        def load():
            return motor_playback.nominal(self.plan, self.hashes, read)

        self.assertEqual(load()["tests"][1]["marks"][0]["kind"], "failure")
        jam["fault_s"] += .01
        with self.assertRaisesRegex(playback.Unavailable, "tick mismatch"):
            load()

    def test_changed_world_cannot_fall_back_silently(self):
        result = studio.motion(self.folder, {**self.hashes, self.world: "0" * 64})
        self.assertFalse(result["available"])
        self.assertNotIn("motor", result)

    def test_rejects_missing_tick_even_with_matching_digest(self):
        data = (self.folder / self.world).read_bytes().replace(b"\n1,", b"\n2,", 1)
        report = json.loads((self.folder / motor_playback.REPORT).read_bytes())
        report["closed_loop"]["cases"][0]["world_sha256"] = digest(data)
        files = {motor_playback.REPORT: json.dumps(report).encode(), self.world: data}
        with self.assertRaises(playback.Unavailable):
            motor_playback.nominal(self.plan, {**self.hashes, self.world: digest(data)},
                                   lambda name: files[name] if name in files else (self.folder / name).read_bytes())

    def test_legacy_and_unresolved_do_not_offer_a_second_trace(self):
        self.assertIsNone(motor_playback.nominal(self.plan, {}, None))
        skipped = b'{"closed_loop":{"status":"skipped"}}'
        self.assertIsNone(motor_playback.nominal(self.plan, self.hashes, lambda name: skipped))
