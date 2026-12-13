"""Drive the actual terminal widgets without a provider account or a browser."""

import contextlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from textual.widgets import Input

from mango import workflow
from mango.ui import Approval, Studio


class StudioTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(contextlib.chdir(root))
        self.enterContext(
            patch.object(workflow.providers, "installed", return_value=["codex", "gemini"])
        )
        self.generate = self.enterContext(patch.object(workflow.providers, "generate"))

    async def test_offline_review_and_explicit_approval(self):
        app = Studio(provider="codex")
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press("ctrl+p")
            self.assertEqual(app.provider, "gemini")
            await pilot.press("ctrl+d")
            await app.workers.wait_for_complete()
            await pilot.pause()
            self.assertEqual(app.result.status, "review")
            self.assertEqual(app.result.project, Path.cwd() / "robots/doodle")
            self.assertFalse((app.result.project / "releases").exists())
            await pilot.click("#guide")
            self.assertEqual(str(app.query_one("#guide").label), "Checks")
            await pilot.click("#revise")
            self.assertEqual(app.focused.id, "change")
            await pilot.press("escape")
            await pilot.click("#approve")
            self.assertIsInstance(app.screen, Approval)
            await pilot.press("escape")
            self.assertFalse((app.result.project / "releases").exists())
            await pilot.pause(0.35)
            await pilot.click("#approve")
            await pilot.click("#confirm")
            await app.workers.wait_for_complete()
            self.assertTrue(app.result.archive.is_file())
            self.assertFalse(app.query_one("#approve").display)
            await pilot.press("escape")
            self.assertEqual(app.page, "home")
            self.assertIn(app.project, app.paths)
            self.generate.assert_not_awaited()

    async def test_prompt_failure_and_resume(self):
        self.generate.side_effect = RuntimeError("Provider disconnected")
        app = Studio(provider="codex")
        async with app.run_test(size=(60, 18)) as pilot:
            app.query_one("#prompt", Input).value = "Draw a square"
            await pilot.press("enter")
            await app.workers.wait_for_complete()
            self.assertIn("Provider disconnected", app.report.plain)
            self.assertTrue(app.query_one("#resume").display)
            self.assertFalse(app.query_one("#approve").display)
            await pilot.press("ctrl+p")
            await pilot.click("#resume")
            await app.workers.wait_for_complete()
            self.assertEqual(self.generate.await_args.args[0], "gemini")
            self.assertIn("Draw a square", self.generate.await_args.args[1])
            self.assertEqual(len(workflow.projects()), 1)
