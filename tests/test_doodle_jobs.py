import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from mango import runner, workflow
from mango.doodle_jobs import Doodle
from mango.jobs import Command, Conflict, Jobs


class DoodleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.project = workflow.demo(root / "robot")
        self.journal = root / "jobs.db"
        self.jobs = self.open_jobs()
        self.create = Command("demo", "first", "create", Doodle.prompt)

    def open_jobs(self):
        jobs = Jobs("demo", self.project, self.journal, Doodle())
        self.addCleanup(jobs.db.close)
        return jobs

    @unittest.skipUnless(os.name == "posix", "POSIX flock inheritance")
    def test_recovery_waits_for_surviving_helper(self):
        with runner.locks.hold(self.project):
            helper = subprocess.Popen(
                [sys.executable, "-c", "import sys; sys.stdin.read()"],
                stdin=subprocess.PIPE,
                pass_fds=runner.locks.helper_fds(self.project),
            )
        with helper:
            with self.assertRaises(runner.locks.Busy):
                self.jobs.recover()
        self.jobs.recover()

    async def test_restore_after_publication(self):
        job = self.jobs.submit(self.create)
        await self.jobs.tasks[job]
        self.assertEqual(self.jobs.status(job).run, "001")
        candidate = runner.snapshot(self.project).candidate
        self.assertTrue(candidate)
        # Restore the crash window after writing the manifest but before either commit.
        state = workflow.session(self.project)
        workflow.write_session(self.project, {**state, "phase": "demo"})
        with self.jobs.db:
            self.jobs.db.execute("DELETE FROM events WHERE state='completed'")
        reopened = self.open_jobs()
        reopened.recover()
        reopened.recover()
        self.assertEqual(reopened.submit(self.create), job)
        self.assertEqual(reopened.status(job).run, "001")
        self.assertEqual(workflow.session(self.project)["phase"], "done")
        self.assertEqual(runner.snapshot(self.project).candidate, candidate)
        self.assertEqual(len(list((self.project / "runs").iterdir())), 1)
        self.assertEqual(sum(e.state == "completed" for e in reopened.events(job)), 1)

    async def test_restore_before_publication(self):
        job = self.jobs.submit(self.create)
        reopened = self.open_jobs()
        with self.assertRaises(runner.locks.Busy):
            reopened.recover()
        self.jobs.submit(Command("demo", "stop", "stop", target=job))
        await self.jobs.tasks[job]
        with self.jobs.db:
            self.jobs.db.execute("DELETE FROM events WHERE state='interrupted'")
        workflow.write_session(self.project, {**workflow.session(self.project), "attempt": job})
        (self.project / "runs/001").mkdir(parents=True)
        reopened.recover()
        self.assertEqual(reopened.status(job).state, "interrupted")
        resume = Command("demo", "again", "resume", target=job)
        attempt = reopened.submit(resume)
        await reopened.tasks[attempt]
        self.assertEqual(reopened.status(attempt).run, "002")
        self.assertEqual(reopened.submit(resume), attempt)

    async def test_refuse_modified_simulation_and_freeform_requests(self):
        with self.assertRaises(Conflict):
            self.jobs.submit(Command("demo", "other", "create", "Another robot"))
        (self.project / "extras/square.py").write_text("raise RuntimeError()")
        with self.assertRaises(Conflict):
            self.jobs.submit(self.create)
        self.assertFalse((self.project / "runs").exists())
