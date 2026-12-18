"""Haito fork: run pruning keeps the newest run, N reviewed runs and approved releases."""

import json
import tempfile
import unittest
from pathlib import Path

from mango import runner


def make(project, number, status):
    folder = project / "runs" / f"{number:03d}"
    folder.mkdir(parents=True)
    (folder / "report.json").write_text(json.dumps({"status": status}))
    if status == "review":
        (folder / "manifest.json").write_text("{}")


class PruneTests(unittest.TestCase):
    def test_prune(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            for number, status in enumerate(["review", "failed", "failed", "review", "review", "failed"], 1):
                make(project, number, status)
            (project / "releases").mkdir()
            (project / "releases" / "v001.zip").write_bytes(b"x")
            removed = runner.prune_runs(project, 1)
            left = sorted(p.name for p in (project / "runs").iterdir())
            # 6 newest (failed but latest), 5 (newest review), 1 (approved). Removed 2, 3, 4
            self.assertEqual(left, ["001", "005", "006"])
            self.assertEqual(sorted(removed), ["002", "003", "004"])
            self.assertEqual(runner.prune_runs(project, 0), [])

    def test_protect(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            for number, status in enumerate(["failed", "review"], 1):
                make(project, number, status)
            runner.prune_runs(project, 1, {"001"})
            self.assertEqual(sorted(p.name for p in (project / "runs").iterdir()), ["001", "002"])
