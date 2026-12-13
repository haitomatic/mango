"""Drive the design loop with local provider responses and the real CAD kernel."""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mango import workflow

BRIEF = "Make a robot base no more than 80 mm wide."


def response(width=75, limit=80):
    return json.dumps(
        {
            "plan": {
                "name": "Platform",
                "assumptions": [],
                "interfaces": [],
                "requirements": [{"id": "R1", "text": "Width at most 80 mm"}],
                "parameters": {"width": width},
                "parts": [
                    {
                        "id": "base",
                        "name": "Base plate",
                        "material": "PLA",
                        "process": "FDM",
                        "print_rotation_deg": [0, 0, 0],
                    }
                ],
                "features": [{"id": "plate", "operation": "Extrude base", "depends_on": []}],
                "checks": [
                    {
                        "id": "base_width",
                        "requirement": "R1",
                        "kind": "size",
                        "part": "base",
                        "axis": "x",
                        "max": limit,
                    }
                ],
            },
            "geometry": {"base": {"steps": [{"shape": "box", "size": ["$width", 55, 3]}]}},
            "guide": "Slice the base flat and check the width.",
        }
    )


class WorkflowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(workflow.providers, "installed", return_value=["codex"]))
        self.generate = self.enterContext(patch.object(workflow.providers, "generate"))
        self.project = workflow.begin(
            BRIEF, "codex", model="test-model", destination=self.root / "robot"
        )
        self.log = []

    async def resume(self):
        return await workflow.resume(self.project, emit=self.log.append)

    async def test_repair_retains_original_limits_and_failed_evidence(self):
        # A larger acceptance limit would hide the defect and must never reach the kernel.
        self.generate.side_effect = [response(90), response(90, limit=100), response(75)]
        result = await self.resume()
        self.assertEqual(self.generate.await_count, 3)
        self.assertEqual(result.status, "review")
        self.assertEqual(result.run.name, "002")
        first = self.project / "runs/001"
        failure = json.loads((first / "report.json").read_text())
        self.assertEqual(failure["status"], "failed")
        failed = next(c for c in failure["checks"] if c["status"] == "fail")
        self.assertAlmostEqual(failed["value"], 90)
        self.assertIn(failed["detail"], self.generate.await_args_list[1].args[1])
        self.assertAlmostEqual(next(c for c in result.checks if c["id"] == "base_width")["value"], 75)
        self.assertEqual(workflow.design(self.project)["plan"]["checks"][0]["max"], 80)
        self.assertTrue((result.run / "print/base.stl").is_file())
        self.assertTrue((result.run / "preview.html").is_file())
        self.assertFalse((self.project / "releases").exists())
        self.assertEqual((await self.resume()).candidate, result.candidate)
        self.assertEqual(self.generate.await_count, 3)

    async def test_kernel_failure_repair_prompt_is_concise_and_private(self):
        # Declarative validation passes. Only the CAD kernel finds that this cut misses the plate.
        missed = json.loads(response())
        missed["geometry"]["base"]["steps"].append(
            {"op": "cut", "shape": "cylinder", "radius": 2, "height": 5, "at": [500, 0, 0]}
        )
        self.generate.side_effect = [json.dumps(missed), response()]
        result = await self.resume()
        self.assertEqual(result.status, "review")
        repair = self.generate.await_args_list[1].args[1]
        diagnostic = repair.split("REPAIR DIAGNOSTIC")[1]
        self.assertIn("base.steps[1] cut misses the part", diagnostic)
        self.assertLess(len(diagnostic), 200)
        for private in (str(self.project), str(Path.home()), "Traceback"):
            self.assertNotIn(private, repair)

    def test_redact_local_paths(self):
        home = str(Path.home())
        text = f"{self.project}/runs/001 failed; helper at {home}/tools/mango.py"
        self.assertEqual(
            workflow.redact(text, self.project), "PROJECT/runs/001 failed; helper at ~/tools/mango.py"
        )

    async def test_invalid_payload_stops_without_writing_or_running_code(self):
        unsupported = json.loads(response())
        unsupported["model.py"] = "raise AssertionError"
        bad_geometry = json.loads(response())
        bad_geometry["geometry"]["base"]["steps"][0]["size"][0] = "$missing"
        self.generate.side_effect = ["invalid JSON", json.dumps(unsupported), json.dumps(bad_geometry)]
        with self.assertRaises(RuntimeError):
            await self.resume()
        self.assertEqual(self.generate.await_count, 3)
        self.assertFalse((self.project / "model.py").exists())
        self.assertFalse((self.project / "runs").exists())
        self.assertIn("missing", workflow.session(self.project)["issue"])

    async def test_cancel_during_build_then_continue_without_second_model_call(self):
        self.generate.return_value = response()
        started = asyncio.Event()

        async def block(*args, **kwargs):
            started.set()
            await asyncio.Future()

        with patch.object(workflow.runner, "run", side_effect=block):
            task = asyncio.create_task(self.resume())
            await asyncio.wait_for(started.wait(), timeout=3)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(workflow.session(self.project)["phase"], "build")
        result = await self.resume()
        self.assertEqual(result.status, "review")
        self.generate.assert_awaited_once()
        self.assertEqual(self.generate.await_args.kwargs["model"], "test-model")
        self.assertIn(BRIEF, self.generate.await_args.args[1])

    async def test_interrupt_during_verification_then_resume_without_a_model_call(self):
        self.generate.return_value = response()
        verifying = asyncio.Event()

        def emit(line):
            if line.startswith("Verify"):
                verifying.set()

        task = asyncio.create_task(workflow.resume(self.project, emit=emit))
        await asyncio.wait_for(verifying.wait(), timeout=120)
        task.cancel()  # The helper is still importing the kernel to read back the STEP file.
        with self.assertRaises(asyncio.CancelledError):
            await task
        interrupted = self.project / "runs/001"
        self.assertFalse((interrupted / "manifest.json").exists())
        self.assertIsNone(workflow.runner.snapshot(self.project).candidate)
        self.assertEqual(workflow.session(self.project)["phase"], "build")
        result = await self.resume()
        self.assertEqual((result.status, result.run.name), ("review", "002"))
        self.generate.assert_awaited_once()
        self.assertFalse((interrupted / "manifest.json").exists())  # Kept as evidence, never a candidate

    async def test_custom_model_revision_preserves_source(self):
        original = workflow.demo(destination=self.root / "original")
        model = original / "model.py"
        custom = b"# Hand-edited geometry\n"
        model.write_bytes(custom)
        prior_state = workflow.session(original)
        with self.assertRaises(ValueError):
            await workflow.resume(original)
        self.assertFalse((original / "runs").exists())
        revised = workflow.begin(
            "Make it smaller", "codex", destination=self.root / "copy", revise=original
        )
        self.assertNotEqual(original, revised)
        self.assertEqual(workflow.session(revised)["seed"]["plan"], workflow.design(original)["plan"])
        self.assertEqual(workflow.session(original), prior_state)
        self.assertEqual(model.read_bytes(), custom)
        self.generate.assert_not_awaited()

    async def test_custom_code_written_during_generation_is_preserved(self):
        model = self.project / "model.py"
        custom = b"# Local edit\n"

        async def delayed(*args, **kwargs):
            model.write_bytes(custom)
            return response()

        self.generate.side_effect = delayed
        with self.assertRaises((RuntimeError, ValueError)):
            await self.resume()
        self.assertEqual(model.read_bytes(), custom)
        self.assertFalse((self.project / "runs").exists())
