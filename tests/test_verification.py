"""Candidate evidence and legacy playback, without importing CAD."""
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mango import SKILL, control, firmware, reference_drive, runner, studio, verification
from test_control import fake_project
from test_plant import BALANCE


class EvidenceTests(unittest.TestCase):
    def project(self, power):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        files = reference_drive.inputs("5133", power)
        project, candidate = fake_project(root, files, run_files={"balance.json": json.dumps(BALANCE)})
        self.project_dir = project
        self.run = project / "runs/001"
        self.listing = self.run / "manifest.json"
        self.assertEqual(runner.snapshot(project).candidate, candidate)
        self.assertIsNone(runner.verify_evidence(self.run, json.loads(self.listing.read_bytes())))
        with self.assertRaises(ValueError):
            verification.stage(self.run)
        self.listing.unlink()

    def test_closed_loop_evidence_is_part_of_review(self):
        self.project(True)
        result = verification.stage(self.run)
        self.assertEqual(result["plant"], "resolved")
        self.assertEqual(result["controller"], "pass")
        out = self.run / "verification"
        inputs = (out / "inputs.json").read_bytes()
        contract = json.loads((out / "control/controller.json").read_bytes())
        self.assertEqual(contract["source"]["manifest_sha256"], hashlib.sha256(inputs).hexdigest())
        self.assertFalse(any(firmware.verify(out / "firmware").values()))
        trace = next((out / "control/traces").glob("*.csv"))
        hashes = {p.relative_to(self.run).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in self.run.rglob("*") if p.is_file()}
        self.listing.write_text(json.dumps(hashes))
        candidate = runner.snapshot(self.project_dir).candidate
        self.assertTrue(candidate)
        runner.verify_evidence(self.run, hashes)
        with self.assertRaisesRegex(ValueError, "different design version"):
            runner.verify_evidence(self.run, {**hashes, "balance.json": "0" * 64})
        approve = [sys.executable, str(SKILL / "scripts/mango.py"), "approve", str(self.project_dir), candidate]
        for file in (trace, out / "control/plant.json", out / "firmware/src/mango_config.c"):
            with self.subTest(file=file):
                original = file.read_bytes()
                file.write_bytes(original + b"edited")
                self.assertEqual(runner.snapshot(self.project_dir).status, "stale")
                with self.assertRaisesRegex(ValueError, "evidence changed"):
                    control.from_run(self.project_dir, candidate)
                denied = subprocess.run(approve, capture_output=True, text=True)
                self.assertNotEqual(denied.returncode, 0)
                self.assertIn("Candidate contents changed", denied.stdout + denied.stderr)
                file.unlink()
                motion = studio.motion(self.run, {**hashes, "simulation.json": "", "trace.csv": ""})
                self.assertFalse(motion["available"])
                self.assertIn("evidence changed", motion["reason"])
                file.write_bytes(original)
        self.assertEqual(runner.snapshot(self.project_dir).candidate, candidate)
        subprocess.run(approve, capture_output=True, check=True)
        self.assertEqual(runner.snapshot(self.project_dir).status, "approved")

    def test_missing_compiler_preserves_logic_only_evidence(self):
        self.project(False)
        with patch("mango.firmware_build.host_compiler", return_value=None):
            result = verification.stage(self.run)
        self.assertEqual(result["result"], "partial")
        self.assertEqual(result["plant"], "unresolved")
        self.assertEqual(result["firmware"]["result"], "unavailable")
        self.assertTrue((self.run / "verification/control/controller-report.json").is_file())
