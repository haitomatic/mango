import asyncio
import tempfile
import unittest
from pathlib import Path

from mango.jobs import Command, Conflict, Jobs, Stage
from mango.runner import locks


class Script:
    current = "v1"
    checkpoint = None

    def __init__(self):
        self.started = asyncio.Event()
        self.finish = asyncio.Event()
        self.calls = []

    def validate(self, project, command):
        pass

    def candidate(self, project):
        assert locks.held(project)
        return self.current

    def resumable(self, project, attempt):
        return self.checkpoint == attempt

    async def execute(self, project, job, command, progress):
        self.calls.append(command.operation)
        progress(Stage.REQUIREMENTS)
        self.started.set()
        try:
            await self.finish.wait()
        except asyncio.CancelledError:
            await asyncio.sleep(0)
            assert locks.held(project)
            self.checkpoint = job
            raise
        progress(Stage.CHECKS)
        self.checkpoint = None
        self.current = "v2"
        return "002"


class JobTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.project = root / "robot"
        self.project.mkdir()
        self.journal = root / "jobs.db"
        self.script = Script()
        self.jobs = self.service()
        self.change = Command("p", "one", "revise", "Widen the base", "v1")

    def service(self, name="p"):
        service = Jobs(name, self.project, self.journal, self.script)
        self.addCleanup(service.db.close)
        return service

    async def test_stop_resume_and_replay(self):
        jobs = self.jobs
        job = jobs.submit(self.change)
        await asyncio.wait_for(self.script.started.wait(), 1)
        self.assertEqual(jobs.submit(self.change), job)
        with self.assertRaises(locks.Busy):
            jobs.submit(Command("p", "two", "revise", "Other", "v1"))
        stop = Command("p", "three", "stop", target=job)
        jobs.submit(stop)
        self.assertEqual(jobs.submit(stop), job)
        await jobs.tasks[job]
        self.assertFalse(locks.held(self.project))
        self.assertEqual([e.state for e in jobs.events(job, after=3)], ["stopping", "interrupted"])
        self.assertEqual([e.sequence for e in jobs.events(job)], [1, 2, 3, 4, 5])
        self.assertEqual(jobs.events(job)[2].stage, "requirements")

        reopened = self.service()
        self.assertEqual(reopened.submit(self.change), job)
        queued = reopened.submit(Command("p", "queued", "resume", target=job))
        reopened.submit(Command("p", "cancel", "stop", target=queued))
        await reopened.tasks[queued]
        self.assertEqual(reopened.latest_job(), job)
        resume = Command("p", "four", "resume", target=job)
        next_job = reopened.submit(resume)
        self.assertNotEqual(job, next_job)
        self.script.finish.set()
        await reopened.tasks[next_job]
        self.assertEqual(reopened.submit(resume), next_job)
        self.assertEqual(self.script.calls, ["revise", "resume"])
        self.assertEqual(reopened.status(next_job).run, "002")
        self.assertEqual(reopened.status(next_job).state, "completed")
        self.assertFalse(locks.held(self.project))
        self.assertEqual(self.service("other").events(job), [])

    async def test_stop_before_start(self):
        job = self.jobs.submit(self.change)
        self.jobs.submit(Command("p", "two", "stop", target=job))
        await self.jobs.tasks[job]
        self.assertEqual(self.script.calls, [])
        self.assertIsNone(self.jobs.latest_job())
        self.assertEqual(self.jobs.status(job).state, "interrupted")
        self.assertFalse(locks.held(self.project))
        with self.assertRaises(Conflict):
            self.jobs.submit(Command("p", "three", "resume", target=job))

    async def test_admission_conflicts(self):
        with locks.hold(self.project), self.assertRaises(locks.Busy):
            self.jobs.submit(self.change)
        for command in (
            Command("other", "one", "create", "Robot"),
            Command("p", "one", "create", "Robot"),
            Command("p", "one", "revise", "Robot", "old"),
        ):
            with self.assertRaises(Conflict):
                self.jobs.submit(command)
        self.script.finish.set()
        job = self.jobs.submit(self.change)
        await self.jobs.tasks[job]
        with self.assertRaises(Conflict):
            self.jobs.submit(Command("p", "one", "revise", "Different", "v1"))

    async def test_failed_create_hides_private_details(self):
        async def fail(*args):
            raise RuntimeError("private provider output")

        self.script.current = None
        self.script.execute = fail
        job = self.jobs.submit(Command("p", "one", "create", "Robot"))
        await self.jobs.tasks[job]
        self.assertEqual(self.jobs.status(job).state, "failed")
        self.assertNotIn("private", str(self.jobs.events(job)))
        self.assertFalse(locks.held(self.project))
