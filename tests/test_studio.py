"""Drive the actual terminal widgets without a provider account or a browser."""

import asyncio
import contextlib
import json
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from textual.widgets import Input

from mango import DOODLE, runner, workflow
from mango.ui import Approval, Studio

LEGACY = Path(__file__).resolve().parent / "fixtures/legacy-0.1.0.zip"


def actions(app):
    """The result buttons a person sees, in order."""
    return [b.id for b in app.query_one("#details .actions").children if b.display]


class StudioTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # Rendering on a busy machine can pass asyncio's 0.1 s debug warning. It is not a failure.
        asyncio.get_running_loop().slow_callback_duration = 1

    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(contextlib.chdir(root))
        self.enterContext(
            patch.object(workflow.providers, "installed", return_value=["codex", "gemini"])
        )
        self.generate = self.enterContext(patch.object(workflow.providers, "generate"))

    async def settle(self, pilot, app, done, timeout=60):
        """Wait for work a dialog starts. Its result reaches the app a message later than the click."""
        for _ in range(int(timeout / 0.05)):
            await app.workers.wait_for_complete()
            if done():
                return
            await pilot.pause(0.05)
        self.fail(app.report.plain)

    async def test_refresh_provider_after_install(self):
        app = Studio(provider="codex")
        async with app.run_test(size=(80, 24)) as pilot:
            with patch.object(workflow.providers, "installed", return_value=["gemini"]):
                await pilot.press("ctrl+p")
                self.assertEqual(app.provider, "gemini")
                app.action_home()
                self.assertEqual(app.provider, "gemini")

    async def test_offline_review_and_explicit_approval(self):
        app = Studio(provider="codex")
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press("ctrl+p")
            self.assertEqual(app.provider, "gemini")
            await pilot.press("ctrl+d")
            await app.workers.wait_for_complete()
            await pilot.pause()
            self.assertEqual(app.result.status, "review")
            # Mango resolves the folder. Windows may report the working folder by its short name.
            self.assertEqual(app.result.project, (Path.cwd() / "robots/doodle").resolve())
            self.assertFalse((app.result.project / "releases").exists())
            # The build log stays folded. The result leads with an outcome, never with approval.
            self.assertFalse(app.query_one("#log").display)
            self.assertEqual(actions(app), ["review", "revise", "view"])
            self.assertIn("Simulated: The tool stays within", app.outcome.plain)
            self.assertIn("Running fit needs a check", app.outcome.plain)
            await pilot.click("#revise")
            self.assertEqual(app.focused.id, "change")
            await pilot.press("escape")
            self.assertEqual(app.focused.id, "review")
            await pilot.click("#revise")
            draft = app.query_one("#change", Input)
            draft.value = "Keep this draft"
            await pilot.click("#review")
            self.assertFalse(draft.display)
            self.assertEqual(draft.value, "Keep this draft")
            self.assertEqual(actions(app), ["approve", "guide", "back"])
            self.assertIn("component_drive_motor", app.report.plain)
            await pilot.click("#guide")
            self.assertEqual(str(app.query_one("#guide").label), "Checks")
            await pilot.click("#approve")
            self.assertIsInstance(app.screen, Approval)
            await pilot.press("escape")
            self.assertFalse((app.result.project / "releases").exists())
            await pilot.pause(0.35)
            await pilot.click("#approve")
            await pilot.click("#confirm")
            await self.settle(pilot, app, lambda: app.result.archive is not None)
            self.assertTrue(app.result.archive.is_file())
            self.assertFalse(app.query_one("#approve").display)
            self.assertEqual(app.decision["state"], "approved")
            await pilot.pause()
            await pilot.click("#review")
            self.assertEqual(actions(app), ["guide", "back"])
            self.assertIn("already approved", app.report.plain)
            await pilot.press("escape")
            self.assertEqual(app.page, "details")
            await pilot.press("escape")
            self.assertEqual(app.page, "home")
            self.assertIn(app.project, app.paths)
            self.generate.assert_not_awaited()

    async def test_unfinished_revision_hides_approval_until_discarded(self):
        with zipfile.ZipFile(LEGACY) as archive:
            archive.extractall("robots")
        project = Path.cwd() / "robots/plate"
        workflow.begin("Make the plate 70 mm wide.", "codex", revise=project)
        app = Studio(project, "review", provider="codex")
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            self.assertIn("Unfinished request  Make the plate 70 mm wide.", app.report.plain)
            self.assertEqual(actions(app), ["resume", "discard", "review"])
            self.assertIn("Unfinished request: Make the plate 70 mm wide.", app.outcome.plain)
            await pilot.click("#review")
            self.assertNotIn("approve", actions(app))
            await pilot.press("escape")
            await pilot.click("#discard")
            await pilot.pause()
            self.assertEqual(app.result.pending, "")
            self.assertNotIn("discard", actions(app))
            await pilot.click("#review")
            self.assertTrue(app.query_one("#approve").display)
        self.generate.assert_not_awaited()

    async def test_a_failed_replay_shows_when_and_where(self):
        project = Path.cwd() / "robots/doodle"
        shutil.copytree(DOODLE, project, ignore=shutil.ignore_patterns("runs", "releases", "__pycache__"))
        plan = json.loads((project / "plan.json").read_text(encoding="utf-8"))
        plan["motion"]["obstacles"] = [
            {"id": "block", "requirement": "R4", "box": {"min": [-10, 70, 0], "max": [10, 80, 30]}}
        ]
        (project / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "motion_clear_block"):
            await runner.run(project, "build", emit=lambda line: None)
        app = Studio(project, "review", provider="codex")
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            report = app.report.plain
            # Failures come first, with the part, the first contact time and the requirement's check.
            self.assertIn("×  motion_clear_block   deck touches obstacle block at 0.561 s", report)
            self.assertLess(report.index("motion_clear_block"), report.index("motion_path"))
            # The summary names the failure and leads with a change, not approval.
            self.assertIn("Motion clear block failed", app.outcome.plain)
            self.assertEqual(actions(app)[0], "revise")
            await pilot.click("#review")
            self.assertNotIn("approve", actions(app))
            self.assertIn("Failed checks block approval.", app.report.plain)
        self.generate.assert_not_awaited()

    async def test_prompt_failure_and_resume(self):
        self.generate.side_effect = RuntimeError("Provider disconnected")
        app = Studio(provider="codex")
        async with app.run_test(size=(60, 18)) as pilot:
            app.query_one("#prompt", Input).value = "Draw a square"
            await pilot.press("enter")
            await app.workers.wait_for_complete()
            self.assertIn("Provider disconnected", app.report.plain)
            self.assertIn("Provider disconnected", app.outcome.plain)
            self.assertEqual(actions(app)[0], "resume")
            self.assertFalse(app.query_one("#approve").display)
            await pilot.press("ctrl+p")
            await pilot.click("#resume")
            await app.workers.wait_for_complete()
            self.assertEqual(self.generate.await_args.args[0], "gemini")
            self.assertIn("Draw a square", self.generate.await_args.args[1])
            self.assertEqual(len(workflow.projects()), 1)
