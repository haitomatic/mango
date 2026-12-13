"""Exercise real publication and CAD without signing in to a provider."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_workflow import BRIEF, response

from mango import runner, workflow
from mango.design_jobs import Design
from mango.jobs import Command, Conflict, Jobs


class DesignJobs(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.project = root / "robot"
        self.project.mkdir()
        self.enterContext(patch.object(workflow.providers, "installed", return_value=["local"]))
        self.enterContext(patch.dict(workflow.providers.PROVIDERS, {"local": "Fixture"}))
        self.generate = self.enterContext(patch.object(workflow.providers, "generate"))
        self.jobs = Jobs("p", self.project, root / "jobs.db", Design("local", "fixture"))
        self.addCleanup(self.jobs.db.close)
        self.create = Command("p", "first", "create", BRIEF)

    async def finish(self, command):
        job = self.jobs.submit(command)
        await self.jobs.tasks[job]
        return self.jobs.status(job)

    async def test_create_revise_and_reject_stale_base(self):
        self.generate.side_effect = [response(75), response(70)]
        first = await self.finish(self.create)
        self.assertEqual(first.run, "001")
        base = runner.snapshot(self.project).candidate
        revision = Command("p", "second", "revise", "Make it 70 mm wide", base)
        second = await self.finish(revision)
        self.assertEqual(second.run, "002")
        self.assertEqual(self.jobs.submit(revision), second.job)
        self.assertIn("Make it 70 mm wide", workflow.intent_file(self.project))
        self.assertEqual(workflow.design(self.project)["plan"]["parameters"]["width"], 70)
        with self.assertRaises(Conflict):
            self.jobs.submit(Command("p", "third", "revise", "Again", base))
        self.assertEqual(self.generate.await_count, 2)

    async def test_stop_provider_and_preserve_edits(self):
        started = asyncio.Event()

        async def wait(*args, **kwargs):
            started.set()
            await asyncio.Event().wait()

        self.generate.side_effect = wait
        job = self.jobs.submit(self.create)
        await asyncio.wait_for(started.wait(), 2)
        self.jobs.submit(Command("p", "stop", "stop", target=job))
        await self.jobs.tasks[job]
        self.assertEqual(self.jobs.status(job).state, "interrupted")
        self.assertEqual(workflow.session(self.project)["attempts_left"], workflow.ATTEMPTS)
        edit = self.project / "guide.md"
        edit.write_text("hand edit")
        resume = Command("p", "resume", "resume", target=job)
        with self.assertRaises(Conflict):
            self.jobs.submit(resume)
        edit.unlink()
        self.generate.side_effect = None
        self.generate.return_value = response()
        self.assertEqual((await self.finish(resume)).run, "001")
        self.assertEqual(self.generate.await_count, 2)

    async def test_provider_failure_preserves_checkpoint(self):
        self.generate.side_effect = RuntimeError("private diagnostics")
        result = await self.finish(self.create)
        self.assertEqual(result.state, "interrupted")
        self.assertNotIn("private", str(self.jobs.events(result.job)))
        self.assertTrue(self.jobs.adapter.resumable(self.project, result.job))
        self.assertEqual(workflow.session(self.project)["attempts_left"], workflow.ATTEMPTS)

    async def test_saved_reply_needs_no_second_call(self):
        self.generate.return_value = response()
        with patch.object(workflow, "publish", side_effect=asyncio.CancelledError):
            stopped = await self.finish(self.create)
        self.assertEqual(stopped.state, "interrupted")
        self.assertEqual(workflow.session(self.project)["phase"], "publish")
        result = await self.finish(Command("p", "resume", "resume", target=stopped.job))
        self.assertEqual(result.run, "001")
        self.generate.assert_awaited_once()
        self.assertNotIn(BRIEF, str(self.jobs.events(stopped.job)))

    async def test_correct_exhausted_request(self):
        self.generate.side_effect = ["invalid"] * workflow.ATTEMPTS + [response(70)]
        failed = await self.finish(self.create)
        self.assertEqual(failed.state, "failed")
        correction = Command("p", "fix", "correct", "Use a 70 mm plate", target=failed.job)
        result = await self.finish(correction)
        self.assertEqual(result.run, "001")
        self.assertIn(BRIEF, self.generate.await_args.args[1])
        self.assertIn(correction.prompt, self.generate.await_args.args[1])
        with self.assertRaises(Conflict):
            self.jobs.submit(Command("p", "again", "correct", "Another", target=failed.job))
