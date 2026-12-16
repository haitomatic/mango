"""Exercise terminal and Studio handoffs with local replies and real CAD builds."""

import asyncio
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from mango import desktop_jobs, evidence, reference_drive, runner, verification, workflow
from mango import project_store as store
from test_control import fake_project
from test_inspection_cart import BRIEF as CART_BRIEF, reply
from test_plant import BALANCE
from test_studio_jobs import api
from test_verification_history import seal
from test_workflow import BRIEF, response


class DesktopJobsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch("mango.desktop_jobs.Path.home", return_value=self.root))
        self.installed = self.enterContext(patch.object(workflow.providers, "installed", return_value=["codex"]))
        self.generate = self.enterContext(patch.object(workflow.providers, "generate", return_value=response()))
        self.project = workflow.begin(BRIEF, "codex", destination=self.root / "Robot")

    def resume(self):
        return asyncio.run(workflow.resume(self.project, emit=lambda _: None))

    def test_cli_saved_build_resumes_once_with_identical_manifest_and_archive(self):
        self.project = workflow.begin(CART_BRIEF, "codex", destination=self.root / "Cart")
        self.generate.return_value = json.dumps(reply())
        with patch.object(runner, "run", side_effect=asyncio.CancelledError), self.assertRaises(asyncio.CancelledError):
            self.resume()
        saved = store.session(self.project)
        self.assertEqual(saved["phase"], "build")
        self.installed.return_value = []
        with desktop_jobs.editing(self.project) as editor, api(self.project, editor) as call:
            session = call("jobs/session")[1]
            self.assertEqual(store.session(self.project), saved)
            self.assertEqual(session["turns"], [CART_BRIEF])
            paused = session["job"]
            self.assertEqual(call("jobs/" + paused)[1]["state"], "interrupted")
            route = f"jobs/{paused}/resume"
            status, accepted = call(route, {"request": "once"})
            self.assertEqual(status, 202)
            self.assertEqual(call(route, {"request": "once"}), (status, accepted))
            call(f"jobs/{accepted['job']}/events")
            self.assertEqual(call(route, {"request": "twice"})[0], 409)
            shown = call("latest/summary")[1]
            candidate = shown["candidate"]
            body = {"candidate": candidate}
            self.assertEqual(call("jobs/approve", body), (200, body))
            status, bundle = call("jobs/bundle", body)
            self.assertEqual(status, 200)
            manifest = json.loads(call("001/manifest.json")[1])
        local = self.resume()
        self.assertEqual((local.candidate, local.run.name), (candidate, "001"))
        self.assertEqual(local.archive.read_bytes(), bundle)
        self.assertEqual(store.read_object(local.run / "manifest.json"), manifest)
        self.assertEqual(shown["checks"], local.checks)
        self.generate.assert_awaited_once()

    def test_controller_fingerprint_and_evidence_survive_editor_reopen(self):
        project, _ = fake_project(self.root / "power", reference_drive.inputs("5133", True),
                                  run_files={"balance.json": json.dumps(BALANCE)})
        run = project / "runs/001"
        (run / "manifest.json").unlink()
        index = verification.stage(run)
        manifest = seal(run)
        store.write_session(project, {"kind": "demo", "phase": "done"})
        original = runner.snapshot(project)
        self.assertTrue(original.candidate)
        with desktop_jobs.editing(project) as editor, api(project, editor) as call:
            shown = call("latest/summary")[1]
            self.assertEqual(shown["verification"], evidence.summary(index))
            self.assertEqual(shown["candidate"], original.candidate)
        self.assertEqual(runner.snapshot(project).candidate, original.candidate)
        self.assertEqual(runner.verify_evidence(run, manifest), index)

    def test_cli_exit_after_publication_does_not_duplicate_the_run(self):
        with (
            patch.object(workflow, "finish_run", side_effect=asyncio.CancelledError),
            self.assertRaises(asyncio.CancelledError),
        ):
            self.resume()
        saved = store.session(self.project)
        self.assertEqual(saved["phase"], "build")
        original = runner.snapshot(self.project)
        with desktop_jobs.editing(self.project) as editor, api(self.project, editor) as call:
            route = f"jobs/{saved['attempt']}/resume"
            self.assertEqual(call("jobs/session")[1]["job"], saved["attempt"])
            with patch.object(runner, "run", side_effect=AssertionError("Unexpected rebuild")) as build:
                job = call(route, {"request": "finish"})[1]["job"]
                call(f"jobs/{job}/events")
                self.assertEqual(call("jobs/" + job)[1]["state"], "completed")
                build.assert_not_called()
        self.assertEqual(store.session(self.project)["replies"]["1"]["run"], "001")
        self.assertEqual(self.resume().candidate, original.candidate)
        self.generate.assert_awaited_once()

    def test_stop_reopen_and_resume_an_older_terminal_request(self):
        state = store.session(self.project)
        for field in ("inputs", "turns", "replies"):
            state.pop(field)
        store.write_session(self.project, state)
        started = threading.Event()

        async def delay(*args, **kwargs):
            started.set()
            await asyncio.Future()

        self.generate.side_effect = delay
        with desktop_jobs.editing(self.project) as editor, api(self.project, editor) as call:
            saved = call("jobs/session")[1]["job"]
            job = call(f"jobs/{saved}/resume", {"request": "begin"})[1]["job"]
            self.assertTrue(started.wait(3))
            self.assertEqual(call(f"jobs/{job}/stop", {"request": "stop"})[0], 202)
            call(f"jobs/{job}/events")
            self.assertEqual(call("jobs/" + job)[1]["state"], "interrupted")
        self.assertEqual(store.session(self.project)["attempts_left"], workflow.ATTEMPTS)
        self.generate.side_effect = None
        with desktop_jobs.editing(self.project) as editor, api(self.project, editor) as call:
            self.assertEqual(call("jobs/session")[1]["job"], job)
            self.assertEqual(self.generate.await_count, 1)
            retry = call(f"jobs/{job}/resume", {"request": "retry"})[1]["job"]
            call(f"jobs/{retry}/events")
            self.assertEqual(call("jobs/session")[1]["replies"]["1"]["run"], "001")
        self.assertEqual(self.generate.await_count, 2)
        self.assertEqual(self.resume().status, "review")

    def test_two_editors_one_writer_and_cli_completion(self):
        first = self.resume()
        started = threading.Event()
        cancelled = threading.Event()

        async def delay(*args, **kwargs):
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        self.generate.side_effect = delay
        change = {"request": "edit", "prompt": "Narrow it", "base": first.candidate}
        with desktop_jobs.editing(self.project) as other, api(self.project, other) as second:
            with (
                desktop_jobs.editing(self.project) as editor,
                api(self.project, editor) as call,
                api(self.project) as review,
            ):
                self.assertEqual(call("jobs", change, **{"X-Mango-Token": other.token})[0], 403)
                self.assertEqual(review("jobs", change, **{"X-Mango-Token": editor.token})[0], 404)
                self.assertEqual(call("jobs/example", {})[0], 409)
                self.assertEqual(call("jobs", {**change, "path": "/other"})[0], 400)
                self.installed.return_value = []
                self.assertEqual(call("jobs", change), (409, {"reason": "provider"}))
                self.installed.return_value = ["codex"]
                status, job = call("jobs", change)
                self.assertEqual(status, 202)
                self.assertTrue(started.wait(3))
                self.assertEqual(second("jobs", change)[0], 409)
                with self.assertRaises(store.locks.Busy):
                    self.resume()
            self.assertTrue(cancelled.is_set())
            self.assertEqual(store.session(self.project)["attempt"], job["job"])
            with self.assertRaisesRegex(ValueError, "unfinished"):
                workflow.begin("Replace pending change", "codex", revise=self.project)
            self.assertEqual(second("jobs/session")[1]["job"], job["job"])
            self.generate.side_effect = None
            self.generate.return_value = response(60)
            latest = self.resume()
            self.assertEqual(latest.run.name, "002")
            self.assertEqual(store.read_object(latest.run / "report.json")["attempt"], job["job"])
            self.assertEqual(second("jobs", change)[0], 409)
            data = second("jobs/session")[1]
            self.assertEqual(data["turns"], [BRIEF, change["prompt"]])
            self.assertEqual(data["replies"]["2"]["run"], latest.run.name)
            self.assertEqual(second("jobs/" + data["job"])[1]["state"], "completed")
            workflow.begin("Add a hole", "codex", revise=self.project)
            self.assertEqual(second("jobs/session")[1]["turns"], [BRIEF, change["prompt"], "Add a hole"])

    def test_draft_survives_reopen_and_is_private_to_this_project(self):
        text = "Keep the same height"
        original = store.session(self.project)
        with desktop_jobs.editing(self.project) as editor, api(self.project, editor) as call:
            self.assertEqual(call("jobs/draft", {"previous": "", "text": text})[0], 202)
            self.assertEqual(call("jobs/draft", {"previous": "", "text": "stale"})[0], 409)
            self.assertEqual(call("jobs/draft", {"previous": text, "text": "a" * 3001})[0], 400)
            self.assertFalse(editor.draft.is_relative_to(self.project))
        other = workflow.begin(BRIEF, "codex", destination=self.root / "Other")
        with desktop_jobs.editing(other) as editor, api(other, editor) as call:
            self.assertEqual(call("jobs/session")[1]["draft"], "")
        with desktop_jobs.editing(self.project) as editor, api(self.project, editor) as call:
            self.assertEqual(call("jobs/session")[1]["draft"], text)
            self.assertEqual(call("jobs/draft", {"previous": text, "text": ""})[0], 202)
            self.assertFalse(editor.draft.exists())
        self.assertEqual(store.session(self.project), original)
        self.generate.assert_not_awaited()

    def test_changed_legacy_checkpoint_cannot_be_resumed_or_run_custom_code(self):
        original = store.session(self.project)
        for name in ("inputs", "turns", "replies"):
            original.pop(name)
        store.write_session(self.project, original)
        with desktop_jobs.editing(self.project) as editor, api(self.project, editor) as call:
            session = call("jobs/session")[1]
            self.assertEqual(session["turns"], [BRIEF])
            (self.project / "guide.md").write_text("A local edit")
            self.assertEqual(call(f"jobs/{session['job']}/resume", {"request": "retry"})[0], 409)
        (self.project / "model.py").write_text("raise AssertionError")
        original["compiler"] = {"sha256": store.compiler_digest(self.project / "model.py")}
        store.write_session(self.project, original)
        with self.assertRaises(desktop_jobs.Unsupported), desktop_jobs.editing(self.project):
            self.fail("Accepted a custom compiler")
        self.generate.assert_not_awaited()
