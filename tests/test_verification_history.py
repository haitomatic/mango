"""Exercise version transitions at the build boundary without CAD or a provider."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from mango import reference_drive, runner, studio, verification
from test_control import fake_project
from test_plant import BALANCE
from test_web_studio import recorded


def seal(run):
    listing = run / "manifest.json"
    hashes = {p.relative_to(run).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in run.rglob("*") if p.is_file() and p != listing}
    listing.write_text(json.dumps(hashes))
    return hashes


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def version(self, number, motor="5133", board="2130", slower=False):
        files = reference_drive.inputs(motor, True, board)
        plan = json.loads(files["plan.json"])
        if slower:
            for command in plan["motion"]["commands"]:
                command["start_s"] *= 1.2
                command["duration_s"] *= 1.2
        replay = recorded(plan)
        files["plan.json"] = replay.pop("source/plan.json").decode()
        project, _ = fake_project(self.root, files, number=number, run_files={"balance.json": json.dumps(BALANCE)})
        run = project / "runs" / number
        (run / "manifest.json").unlink()
        for name, data in replay.items():
            (run / name).write_bytes(data)
        index = verification.stage(run)
        hashes = seal(run)
        runner.verify_evidence(run, hashes)
        return run, index, hashes

    def test_edit_swap_and_restoration_preserve_history(self):
        original = self.version("001")
        changed = self.version("002", board="2135")
        motors = self.version("003", "5135", "2135")
        slower = self.version("004", "5135", "2135", slower=True)
        restored = self.version("005")
        self.assertEqual(len({v[1]["input_id"] for v in (original, changed, motors, slower)}), 4)
        self.assertEqual(original[1]["input_id"], restored[1]["input_id"])
        self.assertEqual([k for k in original[2] if original[2][k] != restored[2][k]], ["verification/index.json"])
        self.assertEqual(original[2].keys(), restored[2].keys())
        for run, _, hashes in (original, changed, motors, slower, restored):
            identity = run.name + "-" + hashlib.sha256((run / "manifest.json").read_bytes()).hexdigest()[:12]
            replay = json.loads(studio.artifact(run, "motion", identity))
            self.assertTrue(replay["available"], replay)
            self.assertEqual(len(replay["motor"]["tests"]), 3)
            self.assertEqual(json.loads((run / "manifest.json").read_bytes()), hashes)
        trace = "verification/control/traces/plant-nominal-world.csv"
        self.assertNotEqual(motors[2][trace], slower[2][trace])
        self.assertNotEqual(changed[2][trace], motors[2][trace])
        # Even if a stale copy is included during assembly and hashed again, reject it.
        path = restored[0] / trace
        before = path.read_bytes()
        path.write_bytes((motors[0] / trace).read_bytes())
        with self.assertRaisesRegex(ValueError, "Trace differs"):
            runner.verify_evidence(restored[0], seal(restored[0]))
        path.write_bytes(before)
        name = "verification/control/controller.json"
        (restored[0] / name).write_bytes((changed[0] / name).read_bytes())
        with self.assertRaisesRegex(ValueError, "different design version"):
            runner.verify_evidence(restored[0], seal(restored[0]))
