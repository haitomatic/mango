"""Fast regression checks for the real-CAD matrix comparator."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1]), *sys.path]):
    from tools import change_parity


class ChangeParityTests(unittest.TestCase):
    def test_only_run_number_is_local_to_the_controller_study(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        run, fresh = root / "002", root / "001"
        index = {"result": "pass", "input_id": "inputs-123456789012"}
        for folder in (run, fresh):
            (folder / "verification").mkdir(parents=True)
            (folder / "verification/index.json").write_text(json.dumps({**index, "run": folder.name}))
            (folder / "motor.step").write_bytes(b"identical vendor file")
        with patch.object(change_parity, "step", side_effect=AssertionError("Parsed an identical STEP")):
            self.assertEqual(change_parity.compare(run, fresh), [])
        path = run / "verification/index.json"
        for change in ({"result": "partial"}, {"input_id": "inputs-ffffffffffff"}):
            path.write_text(json.dumps({**index, **change, "run": run.name}))
            self.assertEqual(change_parity.compare(run, fresh), ["verification/index.json"])
        path.unlink()
        (fresh / "trace.csv").write_text("a missing trace")
        self.assertEqual(change_parity.compare(run, fresh), ["trace.csv", "verification/index.json"])

    def test_history_rejects_reused_versions_and_wrong_restorations(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        steps = []
        for run, motor, identity in [("001", "5133", "a"), ("002", "5135", "b"), ("003", "5133", "a")]:
            folder = root / "runs" / run / "verification"
            folder.mkdir(parents=True)
            (folder / "index.json").write_text(json.dumps({"input_id": identity, "result": "pass"}))
            steps.append({"run": run, "selection": [motor, "2135"], "candidate": run + "-test"})

        def failures():
            failed = []
            def check(label, ok, detail=""):
                if not ok:
                    failed.append(label)
            change_parity.check_history(root, steps, check)
            return failed

        self.assertEqual(failures(), [])
        steps[2]["candidate"] = steps[0]["candidate"]
        (folder / "index.json").write_text(json.dumps({"input_id": "b", "result": "pass"}))
        self.assertEqual(failures(), ["run 003 has a new version", "run 003 restored the original inputs"])
