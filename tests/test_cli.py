"""Check the command-line contract without sending prompts to external services."""

import contextlib
import io
import os
import tempfile
import unittest
from unittest.mock import patch

from mango import cli, workflow


class CLITests(unittest.TestCase):
    def setUp(self):
        self.enterContext(contextlib.chdir(self.enterContext(tempfile.TemporaryDirectory())))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        self.enterContext(patch.dict(os.environ, MANGO_PROVIDER="codex"))
        self.enterContext(
            patch.object(workflow.providers, "installed", return_value=["codex", "claude"])
        )
        self.generate = self.enterContext(patch.object(workflow.providers, "generate"))
        self.generate.side_effect = RuntimeError("Disconnected")

    def test_console_without_the_character_prints_a_placeholder(self):
        # Windows redirects output in its code page, which has no "≤" and no replacement character.
        raw = io.BytesIO()
        console = io.TextIOWrapper(raw, encoding="cp1252", newline="\n")
        with contextlib.redirect_stdout(console):
            self.assertEqual(cli.main(["--plain", "providers"]), 0)
            cli.say("Doodle  ·  within ≤ 1 mm  ·  \ufffd")
            console.flush()
        self.assertIn("Doodle  ·  within ? 1 mm  ·  ?".encode("cp1252"), raw.getvalue())

    def test_select_model_and_resume(self):
        result = cli.main(["--plain", "A pen robot", "-p", "claude", "-m", "test", "-o", "robots/pen"])
        self.assertEqual(result, 1)
        self.assertEqual(self.generate.await_args.args[0], "claude")
        self.assertEqual(self.generate.await_args.kwargs["model"], "test")
        self.assertEqual(cli.main(["--plain", "resume", "pen", "--provider", "codex"]), 1)
        self.assertEqual(self.generate.await_args.args[0], "codex")
        self.assertIsNone(self.generate.await_args.kwargs["model"])
        self.assertIn("A pen robot", self.generate.await_args.args[1])
        self.assertEqual(cli.main(["--plain", "list"]), 0)

    def test_no_implicit_switch_or_overwrite(self):
        self.assertEqual(cli.main(["--plain", "-p", "gemini", "Design a rover"]), 1)
        self.assertEqual(workflow.projects(), [])
        self.assertEqual(cli.main(["--plain", "-o", ".", "Design a rover"]), 1)
        self.generate.assert_not_awaited()

    def test_stdin_and_login(self):
        with patch("sys.stdin", io.StringIO("A two-wheel rover")):
            self.assertEqual(cli.main(["--plain"]), 1)
        self.assertIn("A two-wheel rover", self.generate.await_args.args[1])
        with patch("mango.cli.subprocess.call", return_value=0) as login:
            self.assertEqual(cli.main(["login", "claude"]), 0)
            login.assert_called_once_with(["claude", "auth", "login"])
