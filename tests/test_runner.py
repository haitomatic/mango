"""Exercise CLI integration with the bundled design helper in disposable projects."""

import asyncio
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mango import DOODLE
from mango.runner import run, snapshot, summarize


class RunnerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.project = Path(folder).resolve() / "Test robot"
        shutil.copytree(DOODLE, self.project, ignore=shutil.ignore_patterns("runs", "releases"))

    async def test_progress_approval_and_staleness(self):
        events = []
        result = await run(self.project, emit=events.append)
        self.assertEqual(result.status, "review")
        self.assertEqual(result.run, self.project / "runs/001")
        self.assertTrue(any(result.candidate in line for line in events))
        self.assertTrue(any(c["status"] == "manual" for c in result.checks))
        self.assertEqual(await run(self.project, "status"), result)
        with self.assertRaises(RuntimeError):
            await run(self.project, "approve")
        with self.assertRaisesRegex(RuntimeError, "^Use the exact candidate ID"):
            await run(self.project, "approve", "unreviewed")
        self.assertFalse((self.project / "releases").exists())
        approved = await run(self.project, "approve", result.candidate)
        self.assertTrue(approved.archive.is_file())
        self.assertEqual(approved.status, "approved")
        self.assertEqual(snapshot(self.project), approved)
        receipt = approved.archive.read_bytes()
        with self.assertRaisesRegex(RuntimeError, "^Run 001 is already approved"):
            await run(self.project, "approve", result.candidate)
        self.assertEqual(approved.archive.read_bytes(), receipt)

        self.assertEqual(summarize(approved)["state"], "approved")
        # An edited design asks for a rebuild. An edited run names the file that changed.
        edited = {
            "guide.md": ("stale", []),
            "components.json": ("stale", []),
            f"runs/{result.run.name}/preview.html": ("missing", ["preview.html"]),
        }
        for name, (state, missing) in edited.items():
            path = self.project / name
            original = path.read_bytes()
            path.write_bytes(original + b" ")
            stale = snapshot(self.project)
            self.assertEqual(stale.status, "stale")
            self.assertIsNone(stale.candidate)
            self.assertEqual(stale.missing, missing)
            self.assertEqual(summarize(stale)["state"], state)
            self.assertFalse(summarize(stale)["approval"]["allowed"])
            with self.assertRaises(RuntimeError):
                await run(self.project, "status")
            path.write_bytes(original)
        self.assertEqual(snapshot(self.project), approved)

    async def test_failed_measurement_reaches_repair(self):
        path = self.project / "plan.json"
        plan = json.loads(path.read_bytes())
        plan["checks"][0]["max"] = 70
        path.write_text(json.dumps(plan), encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "width.*100 mm"):
            await run(self.project)
        result = snapshot(self.project)
        self.assertEqual(result.status, "failed")
        self.assertIsNone(result.candidate)
        self.assertIn("width", result.error)

    def test_drafts_and_interrupted_builds_never_run_the_model(self):
        marker = self.project / "executed"
        (self.project / "model.py").write_text(f"open({str(marker)!r}, 'w').close()")
        draft = snapshot(self.project)
        self.assertEqual(draft.name, "Doodle")
        self.assertEqual(draft.status, "draft")
        (self.project / "runs/001").mkdir(parents=True)
        result = snapshot(self.project)
        self.assertIsNone(result.candidate)
        self.assertEqual(result.status, "failed")
        self.assertFalse(marker.exists())

    @unittest.skipUnless(os.name == "posix", "Process group lifecycle")
    async def test_cancellation_stops_descendants(self):
        helper = self.project / "scripts/mango.py"
        helper.parent.mkdir()
        helper.write_text(
            "import subprocess, sys, time\n"
            "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(4)'])\n"
            "print('ready', flush=True)\n"
            "p.wait()\n"
        )
        ready = asyncio.Event()
        with patch("mango.runner.SKILL", self.project):
            task = asyncio.create_task(run(self.project, emit=lambda _: ready.set()))
            await asyncio.wait_for(ready.wait(), timeout=3)
            task.cancel()
            # The descendant inherits stdout. The pipe only closes once both processes have stopped.
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, timeout=2)
