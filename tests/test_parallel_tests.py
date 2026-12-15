"""Prove the parallel runner fails whenever unittest would, and keeps shared fixtures together."""

import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

RUNNER = Path(__file__).resolve().parents[1] / "tools/parallel_tests.py"

PASSING = {
    "test_ok.py": """
        import unittest

        class Fine(unittest.TestCase):
            def test_one(self):
                pass

            def test_two(self):
                pass

            @unittest.skip("not here")
            def test_skipped(self):
                pass
    """,
    "test_shared.py": """
        import os, unittest
        from pathlib import Path

        class Shared(unittest.TestCase):
            @classmethod
            def setUpClass(cls):
                cls.pid = os.getpid()
                log = Path(__file__).with_name("setups.txt")
                log.write_text(log.read_text() + "x" if log.exists() else "x")

            def test_a(self):
                self.assertEqual(os.getpid(), self.pid)

            def test_b(self):
                self.assertEqual(os.getpid(), self.pid)

            def test_c(self):
                self.assertEqual(os.getpid(), self.pid)
    """,
}

BROKEN = {
    "test_bad.py": """
        import unittest

        class Bad(unittest.TestCase):
            def test_fails(self):
                print("noise from the failing test")
                self.assertEqual(1, 2)

            def test_errors(self):
                raise RuntimeError("boom")

            def test_subtest(self):
                for value in (1, 2):
                    with self.subTest(value=value):
                        self.assertEqual(value, 1)

            @unittest.expectedFailure
            def test_unexpected_success(self):
                pass
    """,
    "test_missing.py": """
        import module_that_does_not_exist
    """,
}

SYMBOL = {
    "test_symbol.py": """
        import unittest

        class Symbol(unittest.TestCase):
            def test_open_check(self):
                print("\u25c7  open check")
                self.fail("\u25c7 still open")
    """,
}

CRASH = {
    "test_crash.py": """
        import os, unittest

        class Crash(unittest.TestCase):
            def test_exit(self):
                os._exit(3)
    """,
}


class ParallelRunnerTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def run_on(self, files, *args, env=None):
        for name, text in files.items():
            (self.folder / name).write_text(textwrap.dedent(text), encoding="utf-8")
        return subprocess.run(
            [sys.executable, RUNNER, "-s", self.folder, "-j", "2", *args],
            capture_output=True,
            text=True,
            errors="replace",
            env=env,
            timeout=120,
            check=False,
        )

    def test_passing_suite_and_shared_fixture(self):
        result = self.run_on(PASSING)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Ran 6 tests", result.stdout)
        self.assertIn("OK (skipped=1)", result.stdout)
        self.assertEqual((self.folder / "setups.txt").read_text(), "x")  # setUpClass ran once

    def test_worker_can_import_tools_without_pythonpath(self):
        suite = {"test_import.py": """
            import unittest
            from tools import parallel_tests

            class ImportTest(unittest.TestCase):
                def test_checkout(self):
                    self.assertTrue((parallel_tests.ROOT / "tools/parallel_tests.py").is_file())
        """}
        result = self.run_on(suite, "test_import", env={**os.environ, "PYTHONPATH": ""})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Ran 1 tests", result.stdout)

    def test_every_kind_of_failure_is_reported(self):
        result = self.run_on({**PASSING, **BROKEN})
        out = result.stdout
        self.assertEqual(result.returncode, 1, out + result.stderr)
        self.assertIn("FAIL: test_bad.Bad.test_fails", out)
        self.assertIn("noise from the failing test", out)  # Buffered output comes with the failure
        self.assertIn("ERROR: test_bad.Bad.test_errors", out)
        self.assertIn("RuntimeError: boom", out)
        self.assertIn("test_subtest (value=2)", out)
        self.assertIn("UNEXPECTED SUCCESS: test_bad.Bad.test_unexpected_success", out)
        self.assertIn("module_that_does_not_exist", out)
        self.assertIn("FAILED (failures=2, errors=2, skipped=1, unexpected successes=1)", out)

    def test_a_console_without_the_character_still_gets_the_report(self):
        # Windows runners print to cp1252, which has no "◇", the studio's mark for an open check.
        result = self.run_on(SYMBOL, env={**os.environ, "PYTHONIOENCODING": "cp1252"})
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("FAIL: test_symbol.Symbol.test_open_check", result.stdout)
        self.assertIn("AssertionError: ? still open", result.stdout)
        self.assertIn("FAILED (failures=1)", result.stdout)

    def test_crashed_worker_fails_the_run(self):
        result = self.run_on({**PASSING, **CRASH})
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("The worker running this unit stopped", result.stdout)

    def test_no_tests_is_not_a_pass(self):
        result = self.run_on({})
        self.assertEqual(result.returncode, 5, result.stdout + result.stderr)
        self.assertIn("NO TESTS RAN", result.stdout)


if __name__ == "__main__":
    unittest.main()
