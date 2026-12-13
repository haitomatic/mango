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

    async def failed_request(self):
        """A request whose design and both repairs measure 90 mm against the 80 mm limit."""
        self.generate.side_effect = [response(90)] * workflow.ATTEMPTS
        failed = await self.finish(self.create)
        self.assertEqual(failed.state, "failed")
        newest = runner.history(self.project)[0]
        self.assertEqual((newest["run"], newest["status"], newest["candidate"]), ("003", "failed", None))
        return failed, newest["attempt"]

    def correction(self, failed, **changes):
        fields = {"project": "p", "request": "fix", "operation": "correct", "prompt": "Keep the plate within 80 mm",
                  "target": failed.job, "part": "base", "check": "base_width"}
        return Command(**{**fields, **changes})

    async def test_correct_one_recorded_failure(self):
        failed, attempt = await self.failed_request()
        # The correction is a repair: a reply that relaxes the limit is refused, then 75 mm passes.
        self.generate.side_effect = [response(75, limit=100), response(75)]
        result = await self.finish(self.correction(failed, attempt=attempt))
        self.assertEqual((result.state, result.run), ("completed", "004"))
        first, second = (call.args[1] for call in self.generate.await_args_list[-2:])
        diagnostic = first.split("REPAIR DIAGNOSTIC", 1)[1]
        self.assertIn("Run 003 failed check base_width", diagnostic)
        self.assertIn("90 mm", diagnostic)
        self.assertIn("Correction for part base (Base plate) after check base_width failed in run 003: "
                      "Keep the plate within 80 mm", first)
        self.assertIn("Repair changed acceptance criteria", second)
        self.assertEqual(workflow.design(self.project)["plan"]["checks"][0]["max"], 80)
        state = workflow.session(self.project)
        self.assertEqual(state["turns"][-1], "Base plate · Keep the plate within 80 mm")
        self.assertEqual(state["replies"][str(len(state["turns"]))], {
            "run": "004", "name": "Platform", "part": "base",
            "corrects": {"run": "003", "attempt": attempt, "check": "base_width"},
        })
        # The failed run keeps its evidence and ID beside the new candidate.
        newest, corrected = runner.history(self.project)[:2]
        self.assertEqual((newest["run"], newest["status"]), ("004", "review"))
        self.assertEqual((corrected["run"], corrected["attempt"]), ("003", attempt))

    async def test_a_targeted_correction_must_match_the_failure_shown(self):
        failed, attempt = await self.failed_request()
        older = runner.history(self.project)[1]["attempt"]
        cases = {
            "an older failed run": {"attempt": older},
            "a changed record": {"attempt": "003-" + "0" * 12},
            "a check that did not fail": {"check": "missing"},
            "a part the failure does not name": {"part": "other"},
            "another job": {"target": "f" * 32},
            "no check": {"check": ""},
            "no part": {"part": ""},
        }
        for name, change in cases.items():
            with self.subTest(name), self.assertRaises(Conflict):
                fields = {"attempt": attempt, "request": name.replace(" ", "-"), **change}
                self.jobs.submit(self.correction(failed, **fields))
        report = self.project / "runs/003/report.json"
        original = report.read_bytes()
        report.write_bytes(original.replace(b"90", b"79"))
        with self.assertRaises(Conflict):
            self.jobs.submit(self.correction(failed, attempt=attempt, request="edited"))
        report.write_bytes(original)
        # A failed run never becomes a revision base, and only a correction may name one.
        with self.assertRaises(Conflict):
            self.jobs.submit(Command("p", "rebase", "revise", "Make it wider", attempt))
        with self.assertRaises(Conflict):
            named = Command("p", "named", "revise", "x", "001-" + "a" * 12, attempt=attempt, check="base_width")
            self.jobs.submit(named)
        self.assertEqual(self.generate.await_count, workflow.ATTEMPTS)  # Nothing started
        self.generate.side_effect = [response(75)]
        self.assertEqual((await self.finish(self.correction(failed, attempt=attempt))).run, "004")
