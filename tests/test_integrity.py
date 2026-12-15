"""Project integrity: formats, a 0.1.0 project, interruptions, racing writers and pending requests."""

import asyncio
import contextlib
import copy
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

from mango import cli, geometry, runner, workflow
from mango import project_store as store

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ".agents/skills/mango/scripts"
LEGACY = ROOT / "tests/fixtures/legacy-0.1.0.zip"
LEGACY_ID = "001-e7324205c05e"  # Recorded by Mango 0.1.0 when the fixture was made
schema, locks = workflow.schema, workflow.locks
mute = lambda _: None  # noqa: E731


class Interrupt(BaseException):
    """A crash or Ctrl+C. Like KeyboardInterrupt, ordinary handlers do not catch it."""


def reply(width=70, limit=80):
    """A provider reply for a one-plate design, as tests/test_workflow.py uses."""
    return json.dumps(
        {
            "plan": {
                "name": "Platform",
                "assumptions": [],
                "interfaces": [],
                "requirements": [{"id": "R1", "text": "Width at most 80 mm"}],
                "parameters": {"width": width},
                "parts": [{"id": "base", "name": "Base", "material": "PLA", "process": "FDM"}],
                "features": [{"id": "plate", "operation": "Extrude base", "depends_on": []}],
                "checks": [
                    {"id": "w", "requirement": "R1", "kind": "size", "part": "base", "axis": "x", "max": limit}
                ],
            },
            "geometry": {"base": {"steps": [{"shape": "box", "size": ["$width", 40, 3]}]}},
            "guide": "Print the base flat.",
        }
    )


def tree(project):
    """Digest every file except the lock, which only records which process held the project."""
    return {
        p.relative_to(project).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(project.rglob("*"))
        if p.is_file() and p.relative_to(project).as_posix() != ".mango/lock"
    }


def extract_legacy(folder):
    with zipfile.ZipFile(LEGACY) as archive:
        archive.extractall(folder)
    return Path(folder) / "plate"


def quiet():
    stack = contextlib.ExitStack()
    out, err = io.StringIO(), io.StringIO()
    stack.enter_context(contextlib.redirect_stdout(out))
    stack.enter_context(contextlib.redirect_stderr(err))
    return stack, out, err


class FormatTests(unittest.TestCase):
    def setUp(self):
        self.plan = json.loads(reply())["plan"]

    def test_plan_versions(self):
        schema.validate(self.plan)  # Legacy, without a version
        schema.validate({**self.plan, "format_version": 1})
        schema.validate({**self.plan, "format_version": 2})
        schema.validate({**self.plan, "format_version": 3})
        with self.assertRaisesRegex(ValueError, "format 4, newer than this Mango reads.*Nothing was changed"):
            schema.validate({**self.plan, "format_version": 4})
        for bad in ("1", 0, -1, True, 1.0, None):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "integer format_version"):
                schema.validate({**self.plan, "format_version": bad})
        self.plan["parts"][0]["id"] = "format_version"
        with self.assertRaisesRegex(ValueError, "reserved"):
            schema.validate(self.plan)

    def test_geometry_versions(self):
        recipe = {"base": {"steps": [{"shape": "sphere", "radius": 2}]}}
        self.assertEqual(geometry.parts(recipe), recipe)
        self.assertEqual(geometry.parts({"format_version": 1, **recipe}), recipe)
        geometry.validate({"format_version": 1, **recipe}, {}, {"base"})
        with self.assertRaisesRegex(ValueError, "format 3, newer"):
            geometry.parts({"format_version": 3, **recipe})
        with self.assertRaisesRegex(ValueError, "positive integer"):
            geometry.parts({"format_version": "1", **recipe})

    def test_session_versions(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            legacy = {"intent": "x", "provider": "codex", "model": None, "phase": "build", "issue": ""}
            (project / ".mango.json").write_text(json.dumps(legacy))
            state = workflow.session(project)
            self.assertEqual(state["format_version"], 1)
            self.assertEqual(state["attempts_left"], 2)  # The saved build used one reply
            (project / ".mango.json").write_text(json.dumps({**legacy, "format_version": 7}))
            with self.assertRaisesRegex(ValueError, "format 7, newer"):
                workflow.session(project)

    def test_provider_contract_is_its_own_resource(self):
        contract = workflow.CONTRACT.read_text(encoding="utf-8")
        skill = (SCRIPTS.parent / "references/project.md").read_text(encoding="utf-8")
        blocks = [[json.loads(b.split("```")[0]) for b in doc.split("```json")[1:]] for doc in (contract, skill)]
        self.assertEqual(blocks[0], blocks[1][:2])  # The skill adds the component record example
        base, motion = blocks[0]
        schema.validate(base)
        # Both documents give providers the same motion rules, and the example validates.
        section = [doc.split("## Motion\n")[1].split("\n## ")[0] for doc in (contract, skill)]
        self.assertEqual(section[0].strip(), section[1].strip())
        rover = copy.deepcopy(base)
        rover["parameters"].update(track=80, wheel_diameter=40, counts_per_rev=360)
        rover["requirements"].append({"id": "R3", "text": "Draw a 100 mm line."})
        rover["checks"].append({"id": "line", "requirement": "R3", "kind": "review", "method": "Draw it."})
        for key in ("left_wheel", "right_wheel", "left_motor", "right_motor", "caster", "pen"):
            rover["parts"].append({"id": key, "name": key, "material": "Bought", "process": "Buy"})
        schema.validate({**rover, **motion})
        self.assertEqual(schema.PLAN_FORMAT, base["format_version"])
        with patch.object(sys, "path", [str(SCRIPTS), *sys.path]):
            import components
        records = components.validate(blocks[1][2], {**rover, **motion})
        self.assertEqual([r["quantity"] for r in records["components"]][:3], [2, 1, 4])
        prompt = workflow.instructions("brief", {}, "")
        self.assertIn(contract.strip(), prompt)
        self.assertNotIn("## Plan format", prompt)  # No dependency on the skill document's headings
        self.assertNotIn("## Local workflow", prompt)


class LegacyProjectTests(unittest.IsolatedAsyncioTestCase):
    """A project written by Mango 0.1.0 stays readable, buildable, revisable and approvable."""

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.project = extract_legacy(self.folder)
        self.enterContext(patch.object(workflow.providers, "installed", return_value=["codex"]))

    async def test_recorded_candidate_and_measurements(self):
        before = tree(self.project)
        result = runner.snapshot(self.project)
        self.assertEqual((result.status, result.candidate, result.pending), ("review", LEGACY_ID, ""))
        self.assertEqual((await runner.run(self.project, "status", emit=mute)).candidate, LEGACY_ID)
        self.assertTrue(workflow.editable(self.project))  # The 0.1.0 compiler is recognized by digest

        lines = []
        with patch.dict(os.environ, PYTHONIOENCODING="cp1252"):  # As a Windows pipe would be
            rebuilt = await workflow.build(self.project, lines.append)
        self.assertEqual((rebuilt.status, rebuilt.run.name), ("review", "002"))
        output = "\n".join(map(str, lines))  # The helper writes UTF-8 whatever the console uses
        self.assertIn("  ·  ", output)
        self.assertNotIn("\ufffd", output)
        old = json.loads((self.project / "runs/001/report.json").read_text())
        new = json.loads((rebuilt.run / "report.json").read_text())
        self.assertNotIn("format_version", old)
        self.assertEqual(new["format_version"], 1)
        values = {c["id"]: c.get("value") for c in old["checks"]}
        self.assertEqual(set(values), {c["id"] for c in new["checks"]})
        for check in new["checks"]:
            if values[check["id"]] is not None:
                self.assertAlmostEqual(check["value"], values[check["id"]], places=6, msg=check["id"])
        # A local build reads legacy files as they are. No input or earlier run changes.
        after = tree(self.project)
        self.assertEqual({k: v for k, v in after.items() if not k.startswith("runs/002")}, before)
        self.assertFalse((self.project / ".mango/legacy").exists())

    def test_line_endings_do_not_change_compiler_identity(self):
        model = self.project / "model.py"
        model.write_bytes(model.read_bytes().replace(b"\n", b"\r\n"))
        self.assertTrue(workflow.editable(self.project))  # An editor or checkout changed only line endings
        model.write_bytes(model.read_bytes() + b"# Tuned by hand\r\n")
        self.assertFalse(workflow.editable(self.project))

    async def test_revision_keeps_the_originals_and_saves_current_formats(self):
        names = [".mango.json", "intent.txt", "plan.json", "extras/geometry.json", "guide.md", "model.py"]
        original = {name: (self.project / name).read_bytes() for name in names}
        revised = workflow.begin("Make the plate 70 mm wide.", "codex", revise=self.project)
        self.assertEqual(revised, self.project)  # The 0.1.0 compiler is replaceable, not custom code
        legacy = self.project / ".mango/legacy"
        self.assertEqual({n: (legacy / n).read_bytes() for n in names}, original)

        plan = json.loads(original["plan.json"])
        plan["parameters"]["width"] = 70
        payload = {
            "plan": plan,
            "geometry": json.loads(original["extras/geometry.json"]),
            "guide": original["guide.md"].decode(),
        }
        with patch.object(workflow.providers, "generate", AsyncMock(return_value=json.dumps(payload))):
            result = await workflow.resume(self.project, emit=mute)
        self.assertEqual((result.status, result.run.name), ("review", "002"))
        width = next(c for c in result.checks if c["id"] == "width")
        self.assertAlmostEqual(width["value"], 70)
        self.assertEqual(json.loads((self.project / "plan.json").read_text())["format_version"], schema.PLAN_FORMAT)
        recipe = json.loads((self.project / "extras/geometry.json").read_text())
        self.assertEqual(recipe["format_version"], geometry.FORMAT)
        # Mango writes the compiler with LF line endings, whatever the checkout of its source uses.
        source = workflow.COMPILER.read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual((self.project / "model.py").read_bytes(), source)
        recorded = workflow.session(self.project)["compiler"]["sha256"]
        self.assertEqual(recorded, workflow.compiler_digest(workflow.COMPILER))
        # The originals and the first run are untouched. The earlier candidate stays listed.
        self.assertEqual({n: (legacy / n).read_bytes() for n in names}, original)
        self.assertEqual([r["candidate"] for r in runner.history(self.project)][1], LEGACY_ID)
        stack, out, _ = quiet()
        with stack:
            code = await asyncio.to_thread(cli.main, ["--plain", "review", str(self.project)])
        self.assertEqual(code, 0)
        self.assertIn("Earlier runs", out.getvalue())
        self.assertRegex(out.getvalue(), rf"001\s+superseded\s+{LEGACY_ID}")

    async def test_newer_formats_are_refused_without_changes(self):
        cases = {
            "plan.json": "plan.json uses format 9",
            ".mango.json": ".mango.json uses format 9",
            "extras/geometry.json": "geometry.json uses format 9",
        }
        for name, message in cases.items():
            with self.subTest(name=name):
                project = extract_legacy(self.folder / name.replace("/", "-"))
                path = project / name
                path.write_text(json.dumps({**json.loads(path.read_text()), "format_version": 9}))
                before = tree(project)
                actions = [
                    lambda: workflow.build(project, mute),
                    lambda: workflow.resume(project, mute),
                    lambda: workflow.approve(project, LEGACY_ID, mute),
                    lambda: asyncio.to_thread(workflow.begin, "Change", "codex", revise=project),
                ]
                for action in actions:
                    with self.assertRaisesRegex((ValueError, RuntimeError), message):
                        await action()
                self.assertEqual(tree(project), before)
        # A report from a newer Mango is never treated as a candidate.
        report = self.project / "runs/001/report.json"
        report.write_text(json.dumps({**json.loads(report.read_text()), "format_version": 9}))
        result = runner.snapshot(self.project)
        self.assertIsNone(result.candidate)
        self.assertIn("newer than this Mango", result.error)
        with self.assertRaisesRegex(RuntimeError, "newer"):
            await workflow.approve(self.project, LEGACY_ID, mute)
        self.assertFalse((self.project / "releases").exists())


class FakeBuilds:
    """Snapshot inputs like the helper, without CAD. Records what each build saw."""

    def __init__(self):
        self.seen = []

    async def __call__(
        self, project, action="build", candidate=None, emit=None, *, locked=False, attempt=None, recipe_only=False
    ):
        if action == "status":
            result = runner.snapshot(project)
            if not result.candidate:
                raise RuntimeError(result.error or "No candidate")
            return result
        assert locked and locks.held(project), "Builds must run under the project lock"
        self.seen.append(workflow.digests(project))
        run = project / "runs" / f"{len(self.seen):03d}"
        for name in workflow.SAVED:
            (run / "source" / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(project / name, run / "source" / name)
        (run / "report.json").write_text(json.dumps({"format_version": 1, "status": "review", "checks": []}))
        listing = {
            p.relative_to(run).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in run.rglob("*")
            if p.is_file()
        }
        (run / "manifest.json").write_text(json.dumps(listing))
        return runner.snapshot(project)


class InterruptionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(workflow.providers, "installed", return_value=["codex"]))
        self.builds = FakeBuilds()
        self.enterContext(patch.object(workflow.runner, "run", self.builds))
        self.count = 0

    async def asyncSetUp(self):
        # The matrix saves many files between awaits by design. Debug mode would report that as slow.
        asyncio.get_running_loop().slow_callback_duration = 5

    def project(self, name):
        return workflow.begin("Make a plate.", "codex", destination=self.root / name)

    async def resume(self, project, generate):
        with patch.object(workflow.providers, "generate", generate):
            return await workflow.resume(project, emit=mute)

    async def test_interrupt_before_and_after_every_write(self):
        # Record the writes of an uninterrupted request.
        log, original = [], store.write

        def record(path, value):
            log.append((path.name, value if isinstance(value, dict) else None))
            original(path, value)

        clean = self.project("clean")
        with patch.object(store, "write", record):
            await self.resume(clean, AsyncMock(return_value=reply()))
        saved = next(i for i, (_, v) in enumerate(log, 1) if v and v.get("phase") == "publish")
        self.assertEqual(len(log), 9)  # session, reply, five files, built, done
        expected = workflow.targets("Make a plate.", json.loads(reply()))

        for index in range(1, len(log) + 1):
            for when in ("before", "after"):
                with self.subTest(write=index, when=when, file=log[index - 1][0]):
                    project = self.project(f"{when}-{index}")
                    calls = {"n": 0}

                    def crash(path, value, index=index, when=when):
                        calls["n"] += 1
                        if calls["n"] == index and when == "before":
                            raise Interrupt
                        original(path, value)
                        if calls["n"] == index and when == "after":
                            raise Interrupt

                    generate = AsyncMock(return_value=reply())
                    self.builds.seen.clear()
                    with patch.object(store, "write", crash), self.assertRaises(Interrupt):
                        await self.resume(project, generate)
                    # A killed process can leave a temporary file next to its target.
                    (project / f"{workflow.TEMP}killed").write_text("partial")
                    await self.resume(project, generate)
                    builds = len(self.builds.seen)
                    second = await self.resume(project, generate)

                    lost_reply = when == "before" and index == saved
                    self.assertEqual(generate.await_count, 2 if lost_reply else 1)
                    self.assertEqual(len(self.builds.seen), builds)  # The second resume is a status check
                    self.assertEqual(second.status, "review")
                    state = workflow.session(project)
                    self.assertEqual((state["phase"], state["attempts_left"]), ("done", 2))
                    self.assertNotIn("response", state)
                    final = {name: workflow.text_digest(text) for name, text in expected.items()}
                    self.assertEqual(workflow.digests(project), final)
                    for seen in self.builds.seen:
                        self.assertEqual(seen, final)  # Every build saw one complete generation
                    self.assertEqual(list(project.rglob(workflow.TEMP + "*")), [])

    async def test_edit_after_a_crash_is_never_overwritten(self):
        project = self.project("edited")
        calls, original = {"n": 0}, store.write

        def crash_after_plan(path, value):
            original(path, value)
            calls["n"] += 1
            if path.name == "plan.json":
                raise Interrupt

        generate = AsyncMock(return_value=reply())
        with patch.object(store, "write", crash_after_plan), self.assertRaises(Interrupt):
            await self.resume(project, generate)
        guide = project / "guide.md"
        guide.write_text("My own notes\n")  # Written by the user before resuming
        with self.assertRaisesRegex(ValueError, "guide.md changed while Mango was saving"):
            await self.resume(project, generate)
        self.assertEqual(guide.read_text(), "My own notes\n")
        self.assertEqual(workflow.session(project)["phase"], "publish")
        self.assertEqual(self.builds.seen, [])
        guide.unlink()  # The user moves the edit aside
        result = await self.resume(project, generate)
        self.assertEqual(result.status, "review")
        generate.assert_awaited_once()

    async def test_cancelled_call_uses_no_attempt(self):
        project = self.project("cancel")
        started = asyncio.Event()

        async def hang(*args, **kwargs):
            started.set()
            await asyncio.Future()

        task = asyncio.create_task(self.resume(project, hang))
        await asyncio.wait_for(started.wait(), 3)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(workflow.session(project)["attempts_left"], workflow.ATTEMPTS)

    async def test_locked_entry_point_rejects_an_unlocked_writer_before_work(self):
        project = self.project("unlocked")
        before = tree(project)
        with patch.object(workflow.providers, "generate") as generate:
            with self.assertRaisesRegex(RuntimeError, "project lock"):
                await workflow.resume_locked(project, emit=mute)
            generate.assert_not_awaited()
        self.assertEqual(tree(project), before)
        self.assertEqual(self.builds.seen, [])

    async def test_invalid_geometry_is_repair_context_but_never_published(self):
        project = self.project("geometry")
        broken = json.loads(reply())
        broken["geometry"]["base"]["steps"][0]["size"][0] = "$missing"
        replies = iter([json.dumps(broken), reply(width=90, limit=100), reply(width=75)])
        prompts = []

        async def generate(provider, prompt, *, model):
            self.assertFalse((project / "plan.json").exists())
            prompts.append(prompt)
            return next(replies)

        events = []
        with patch.object(workflow.providers, "generate", generate):
            await workflow.resume(project, emit=mute, observe=events.append)
        self.assertEqual(events, ["call", "invalid_plan", "call", "invalid_plan", "call", "build"])
        self.assertIn(json.dumps(broken, ensure_ascii=False), prompts[1])
        self.assertIn("acceptance criteria", prompts[2])
        self.assertEqual(len(self.builds.seen), 1)
        self.assertEqual(store.design(project)["plan"]["checks"][0]["max"], 80)

    async def test_repair_allowance_survives_restarts(self):
        project = self.project("allowance")
        with self.assertRaises(Interrupt):
            await self.resume(project, AsyncMock(side_effect=["not json", Interrupt()]))
        self.assertEqual(workflow.session(project)["attempts_left"], 2)
        rest = AsyncMock(side_effect=["not json", "still not json", AssertionError("fourth call")])
        with self.assertRaisesRegex(RuntimeError, "Stopped after two repair attempts"):
            await self.resume(project, rest)
        self.assertEqual(rest.await_count, 2)
        never = AsyncMock(side_effect=AssertionError("no call after the allowance is spent"))
        with self.assertRaisesRegex(RuntimeError, "mango revise"):
            await self.resume(project, never)
        never.assert_not_awaited()

    async def test_criteria_survive_restarts(self):
        project = self.project("criteria")
        failing = AsyncMock(side_effect=[reply(width=90), Interrupt()])
        real = self.builds

        async def fail_once(project, action="build", candidate=None, emit=None, *, locked=False, **options):
            if action == "build" and not real.seen:
                real.seen.append(None)
                raise RuntimeError("w: base along X measured 90 mm (max 80 mm)")
            return await real(project, action, candidate, emit, locked=locked, **options)

        with patch.object(workflow.runner, "run", fail_once), self.assertRaises(Interrupt):
            await self.resume(project, failing)
        self.assertEqual(failing.await_count, 2)
        # After a restart a repair still may not relax the frozen limit.
        relaxed = AsyncMock(side_effect=[reply(width=90, limit=100), reply(width=75)])
        with patch.object(workflow.runner, "run", fail_once):
            result = await self.resume(project, relaxed)
        self.assertEqual(result.status, "review")
        self.assertIn("acceptance criteria", relaxed.await_args_list[1].args[1])
        self.assertEqual(json.loads((project / "plan.json").read_text())["checks"][0]["max"], 80)


@unittest.skipUnless(os.name == "posix", "Uses POSIX process signals")
class RaceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.project = extract_legacy(self.folder)
        self.enterContext(patch.object(workflow.providers, "installed", return_value=["codex"]))
        self.generate = self.enterContext(patch.object(workflow.providers, "generate"))

    def hold_elsewhere(self):
        code = (
            f"import sys, time; sys.path.insert(0, {str(SCRIPTS)!r}); import lock\n"
            f"with lock.hold({str(self.project)!r}):\n"
            "    print('held', flush=True)\n"
            "    time.sleep(60)\n"
        )
        holder = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        self.addCleanup(holder.stdout.close)
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        self.assertEqual(holder.stdout.readline().strip(), "held")
        return holder

    async def test_second_writer_gets_a_clear_conflict(self):
        holder = self.hold_elsewhere()
        before = tree(self.project)
        conflict = rf"Another Mango process \(pid {holder.pid}\) is changing plate"
        for action in (
            lambda: workflow.resume(self.project, mute),
            lambda: workflow.build(self.project, mute),
            lambda: workflow.approve(self.project, LEGACY_ID, mute),
            lambda: asyncio.to_thread(workflow.discard, self.project),
            lambda: asyncio.to_thread(workflow.begin, "Change", "codex", revise=self.project),
        ):
            with self.assertRaisesRegex(locks.Busy, conflict):
                await action()
        stack, out, err = quiet()
        with stack:
            code = await asyncio.to_thread(cli.main, ["--plain", "build", str(self.project)])
        self.assertEqual(code, 1)
        self.assertIn("Another Mango process", err.getvalue())
        helper = subprocess.run(
            [sys.executable, SCRIPTS / "mango.py", "build", self.project],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(helper.returncode, 1)
        self.assertIn("Another Mango process", helper.stdout)
        self.assertEqual(tree(self.project), before)
        self.generate.assert_not_awaited()

        holder.kill()  # A crashed holder must not leave the project locked.
        holder.wait()
        self.assertEqual((await runner.run(self.project, "approve", LEGACY_ID, mute)).status, "approved")

    async def test_writers_in_one_process_conflict(self):
        release = asyncio.Event()
        workflow.begin("Make the plate 70 mm wide.", "codex", revise=self.project)

        async def wait(*args, **kwargs):
            await release.wait()
            raise RuntimeError("Provider disconnected")

        self.generate.side_effect = wait
        first = asyncio.create_task(workflow.resume(self.project, emit=mute))
        await asyncio.sleep(0.1)
        with self.assertRaisesRegex(locks.Busy, "already changing plate in this process"):
            await workflow.resume(self.project, emit=mute)
        release.set()
        with self.assertRaisesRegex(RuntimeError, "disconnected"):
            await first
        self.assertEqual(self.generate.await_count, 1)


class PendingRequestTests(unittest.TestCase):
    """An earlier candidate must never pass for a change that has not been designed yet."""

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(contextlib.chdir(self.folder))
        self.project = extract_legacy(self.folder / "robots")
        self.enterContext(patch.object(workflow.providers, "installed", return_value=["codex"]))
        generate = self.enterContext(patch.object(workflow.providers, "generate"))
        generate.side_effect = RuntimeError("Provider disconnected")

    def cli(self, *args):
        stack, out, err = quiet()
        with stack:
            code = cli.main(["--plain", *args])
        return code, out.getvalue(), err.getvalue()

    def test_visible_everywhere_and_blocks_approval_until_discarded(self):
        request = "Make the plate 70 mm wide."
        self.assertEqual(self.cli("revise", "plate", request)[0], 1)
        result = runner.snapshot(self.project)
        self.assertEqual((result.status, result.candidate, result.pending), ("review", LEGACY_ID, request))
        code, listing, _ = self.cli("list")
        self.assertIn("pending", listing)
        self.assertIn(request, listing)
        for command in ("status", "review"):
            code, out, _ = self.cli(command, "plate")
            self.assertEqual(code, 0)
            self.assertIn(f"Pending    {request}", out)
            self.assertIn("predates", out)
        code, _, err = self.cli("approve", "plate", LEGACY_ID)
        self.assertEqual(code, 1)
        self.assertIn("unfinished", err)
        self.assertFalse((self.project / "releases").exists())

        code, out, _ = self.cli("discard", "plate")
        self.assertEqual(code, 0)
        self.assertIn(request, out)
        self.assertEqual(runner.snapshot(self.project).pending, "")
        self.assertEqual(self.cli("discard", "plate")[0], 1)  # Nothing left to discard
        self.assertEqual(self.cli("approve", "plate", LEGACY_ID)[0], 0)
        self.assertEqual(runner.snapshot(self.project).status, "approved")


if __name__ == "__main__":
    unittest.main()
