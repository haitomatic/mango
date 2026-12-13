"""Exercise the adapters without provider credentials, network access or billable calls."""

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mango import providers


@unittest.skipUnless(os.name == "posix", "The mock command uses a POSIX shebang")
class ProviderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, PATH=str(self.root)))

    def command(self, provider, body):
        path = self.root / provider
        path.write_text(f"#!{sys.executable}\nimport os, sys\n" + body)
        path.chmod(0o700)

    async def test_prompt_delivery(self):
        prompt = 'Build a 50 × 60 mm robot.\n$HOME "quote" --option'
        for provider in providers.PROVIDERS:
            self.command(
                provider,
                """
import json, pathlib
options = sys.argv[1:]
policy = ""
if "--policy" in options:
    policy = pathlib.Path(options[options.index("--policy") + 1]).read_text()
print(json.dumps([options, os.getcwd(), os.listdir(), sys.stdin.read(), policy]))
print("ignore diagnostic output", file=sys.stderr)
""",
            )
            with self.subTest(provider=provider):
                text = await providers.generate(provider, prompt, model="test-model")
                args, directory, contents, received, policy = json.loads(text)
                self.assertEqual(received, prompt)
                self.assertEqual(contents, [])
                self.assertFalse(Path(directory).exists())
                self.assertNotIn(prompt, args)
                self.assertEqual(args[args.index("--model") + 1], "test-model")
                if provider == "codex":
                    self.assertEqual(args[args.index("--sandbox") + 1], "read-only")
                    self.assertEqual(args[-1], "-")
                elif provider == "claude":
                    self.assertEqual(args[args.index("--tools") + 1], "")
                    self.assertIn("--strict-mcp-config", args)
                else:
                    self.assertIn('decision = "deny"', policy)
                    self.assertIn('toolName = "*"', policy)
        self.assertEqual(providers.installed(), list(providers.PROVIDERS))

    async def test_login_and_discovery(self):
        self.assertEqual(providers.installed(), [])
        self.assertEqual(providers.login_command("codex"), ["codex", "login"])
        self.assertEqual(providers.login_command("claude"), ["claude", "auth", "login"])
        self.assertEqual(providers.login_command("gemini"), ["gemini"])
        with self.assertRaisesRegex(RuntimeError, "Install"):
            await providers.generate("gemini", "test")
        with self.assertRaisesRegex(RuntimeError, "Choose"):
            await providers.generate("unknown", "test")
        self.command("codex", "print('not run')")
        with self.assertRaisesRegex(RuntimeError, "model"):
            await providers.generate("codex", "test", model="--bad-flag")

    async def test_diagnostics_stay_private(self):
        self.command("claude", "print('secret1')\nprint('secret2',file=sys.stderr)\nsys.exit(1)")
        with self.assertRaisesRegex(RuntimeError, "claude auth login") as error:
            await providers.generate("claude", "secret prompt")
        self.assertNotIn("secret", str(error.exception))
        self.command("codex", "print(' ')")
        with self.assertRaisesRegex(RuntimeError, "codex login"):
            await providers.generate("codex", "test")
        self.command("gemini", "sys.exit('quota exceeded')")
        with self.assertRaisesRegex(RuntimeError, "usage limit"):
            await providers.generate("gemini", "test")

    async def test_gemini_at_reference_stays_text(self):
        self.command("gemini", "print(sys.stdin.read())")
        self.assertEqual(await providers.generate("gemini", "Look @part"), r"Look \@part")

    async def test_timeout(self):
        self.command("claude", "import time\ntime.sleep(10)")
        with (
            patch.object(providers, "_TIMEOUT_SECONDS", 0.10),
            self.assertRaisesRegex(RuntimeError, "timed out"),
        ):
            await providers.generate("claude", "test")

    async def test_cancel_reaps_cli_child(self):
        import fcntl

        ready = self.root / "ready"
        self.command(
            "codex",
            f"""
import fcntl, signal, time
if not os.fork():
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    out = open({str(ready)!r}, 'w')
    fcntl.flock(out, fcntl.LOCK_EX)
    print("running", file=out, flush=True)
time.sleep(10)
""",
        )
        task = asyncio.create_task(providers.generate("codex", "test"))
        async with asyncio.timeout(3):
            while not ready.exists() or not ready.read_text():
                await asyncio.sleep(0.02)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            # Releasing the file lock proves the child exited even in containers
            # where the init process does not reap orphan zombies promptly.
            with ready.open() as stream:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
