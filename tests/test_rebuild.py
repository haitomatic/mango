"""Rebuilds: one edit gives one coherent candidate, undo gives a fresh one, and interruptions converge.

A stand-in for the CAD helper snapshots the inputs as a run, so these tests need no vendor CAD.
The real-CAD comparison with fresh builds is tools/change_parity.py.
"""

import asyncio
import csv
import hashlib
import json
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from mango import reference_drive, runner, skill_module, studio, workflow
from mango import project_store as store
from mango.doodle_jobs import Doodle
from mango.drive import catalog
from mango.jobs import Command, Conflict, Jobs
from test_interfaces import boxes

INPUTS = ("intent.txt", "plan.json", "model.py", "guide.md", "components.json", "extras")
MODELS = {"motor": b"motor", "driver": b"driver", "regulator": b"regulator"}
SMALLER = b"smaller"  # The 2135 STEP in these fixtures


def fixture(number="5133", *, board="2130"):
    data = catalog(number, board=board)
    for role, content in MODELS.items():
        data[role]["step_sha256"] = hashlib.sha256(content).hexdigest()
    if board == "2135":
        data["driver"]["step_sha256"] = hashlib.sha256(SMALLER).hexdigest()
    return data


def models(directory, *, power=False, board="2130"):
    chosen = {**MODELS, "driver": SMALLER if board == "2135" else MODELS["driver"]}
    return chosen if power else {k: v for k, v in chosen.items() if k != "regulator"}


def inputs(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for name in INPUTS for p in store.iter_files(folder / name)}


class Builds:
    """Stands in for the CAD helper: stage the inputs as a run, then publish it with one rename."""

    def __init__(self, real):
        self.real = real  # Status and approval use the real helper
        self.fail = None  # plan -> error text, or None for a reviewable run
        self.gate = None  # An asyncio.Event the build waits on after staging its sources
        self.started = 0

    async def __call__(self, project, action="build", candidate=None, emit=None, *, locked=False, attempt=None,
                       recipe_only=False):
        if action != "build":
            return await self.real(project, action, candidate, emit or (lambda _: None), locked=locked)
        assert locked
        runs = project / "runs"
        runs.mkdir(exist_ok=True)
        staging = runs / ".staging"
        shutil.rmtree(staging, ignore_errors=True)
        number = f"{max((int(p.name) for p in runs.iterdir() if p.name.isdecimal()), default=0) + 1:03d}"
        run = staging / number
        for name, data in inputs(project).items():
            (run / "source" / name).parent.mkdir(parents=True, exist_ok=True)
            (run / "source" / name).write_bytes(data)
        self.started += 1
        if self.gate:
            await self.gate.wait()
        plan = json.loads((run / "source/plan.json").read_text(encoding="utf-8"))
        records = json.loads((run / "source/components.json").read_text(encoding="utf-8"))
        nets = json.loads((run / "source/extras/netlist.json").read_text(encoding="utf-8"))["nets"]
        error = self.fail(plan) if self.fail else None
        meshes = [{"id": key, "points": [list(low), list(high)], "faces": []}
                  for key, (low, high) in boxes(plan, records).items()]
        (run / "preview.html").write_bytes(studio.MODEL_TAG + json.dumps(
            {"origin_mm": [0, 0, 0], "meshes": meshes}).encode() + b"</script>")
        with (run / "connections.csv").open("w", newline="", encoding="utf-8") as stream:
            csv.writer(stream).writerows(skill_module("electronics").connections(nets))
        check = {"id": "fit", "status": "fail" if error else "pass", "detail": error or "fits"}
        report = {"format_version": 1, "status": "failed" if error else "review", "checks": [check]}
        if attempt:
            report["attempt"] = attempt
        (run / "report.json").write_text(json.dumps(report), encoding="utf-8")
        listing = {p.relative_to(run).as_posix(): store.digest(p) for p in store.iter_files(run)}
        if error:
            record = {"format_version": 1, "run": number, "status": "failed", "files": listing}
            (run / "attempt.json").write_text(json.dumps(record), encoding="utf-8")
        else:
            (run / "manifest.json").write_text(json.dumps(listing), encoding="utf-8")
        run.rename(runs / number)
        staging.rmdir()
        result = runner.snapshot(project)
        if error:
            raise RuntimeError(result.error)
        return result


class RebuildTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(reference_drive, "catalog", side_effect=fixture))
        self.enterContext(patch.object(reference_drive, "driver", side_effect=lambda n: fixture(board=n)["driver"]))
        self.enterContext(patch.object(reference_drive, "load_models", side_effect=models))
        self.builds = Builds(runner.run)
        self.enterContext(patch.object(runner, "run", self.builds))
        workspace = self.root / "workspace"
        workspace.mkdir()
        self.project = workflow.demo(workspace / "project", cad_dir=self.root, power=True)
        (workspace / "boards").mkdir()
        (workspace / "boards/driver.step").write_bytes(MODELS["driver"])
        (workspace / "boards/driver-2135.step").write_bytes(SMALLER)
        self.journal = self.root / "jobs.db"
        self.requests = 0

    async def asyncSetUp(self):
        self.jobs = self.open_jobs()
        await self.finish(self.submit("create", Doodle.prompt))
        self.first = runner.snapshot(self.project).candidate

    def open_jobs(self):
        jobs = Jobs("workspace", self.project, self.journal, Doodle())
        self.addCleanup(jobs.db.close)
        return jobs

    def submit(self, operation, prompt="", base="", target="", part="", jobs=None):
        self.requests += 1
        command = Command("workspace", f"r{self.requests}", operation, prompt, base, target, part)
        return (jobs or self.jobs).submit(command)

    async def finish(self, job, jobs=None):
        jobs = jobs or self.jobs
        await asyncio.gather(jobs.tasks[job], return_exceptions=True)
        return jobs.status(job)

    async def change(self, part, number):
        job = self.submit("revise", number, self.candidate(), part="driver" if part == "driver" else "")
        return job, await self.finish(job)

    def candidate(self):
        return Doodle().candidate(self.project)

    def fresh(self, motor, board):
        """Inputs of a new project built directly with this selection."""
        folder = self.root / f"fresh-{motor}-{board}-{self.requests}"
        return inputs(workflow.demo(folder, cad_dir=self.root, power=True, motor=motor, board=board))

    def state(self):
        files = {p.relative_to(self.project).as_posix(): p.read_bytes() for p in store.iter_files(self.project)}
        return files, store.session(self.project), runner.snapshot(self.project).candidate

    def assert_matches(self, event, motor, board):
        """The run and the project hold exactly the inputs a fresh project with this selection starts from."""
        self.assertEqual(event.state, "completed")
        expected = self.fresh(motor, board)
        self.assertEqual(inputs(self.project), expected)
        self.assertEqual(inputs(self.project / "runs" / event.run / "source"), expected)
        self.assertEqual(runner.snapshot(self.project).candidate.split("-")[0], event.run)

    async def test_change_twice_then_undo_both_in_turn(self):
        driver_job, event = await self.change("driver", "2135")
        self.assert_matches(event, "5133", "2135")
        changed = runner.snapshot(self.project).candidate
        await workflow.approve(self.project, changed, lambda _: None)
        motor_job, event = await self.change("motor", "5135")
        self.assert_matches(event, "5135", "2135")

        undo = self.submit("undo", base=self.candidate(), target=motor_job)
        event = await self.finish(undo)
        self.assert_matches(event, "5133", "2135")
        self.assertEqual(inputs(self.project / "runs/004/source"), inputs(self.project / "runs/002/source"))
        undo = self.submit("undo", base=self.candidate(), target=driver_job)
        event = await self.finish(undo)
        self.assert_matches(event, "5133", "2130")
        self.assertEqual(inputs(self.project / "runs/005/source"), inputs(self.project / "runs/001/source"))

        # Each change is recorded with the job: base, kept requirements, selection and model hashes.
        changes = store.session(self.project)["changes"]
        self.assertEqual([(c["operation"], c["part"], c["from"], c["to"], c["run"], c["status"]) for c in changes], [
            ("revise", "driver", "2130", "2135", "002", "completed"),
            ("revise", "motor", "5133", "5135", "003", "completed"),
            ("undo", "motor", "5135", "5133", "004", "completed"),
            ("undo", "driver", "2135", "2130", "005", "completed")])
        self.assertEqual([c["undoes"] for c in changes], [None, None, motor_job, driver_job])
        self.assertEqual(changes[0]["base"], self.first)
        self.assertEqual(len({c["requirements"] for c in changes}), 1)
        self.assertEqual(changes[1]["models"]["extras/driver.step"], hashlib.sha256(SMALLER).hexdigest())
        self.assertEqual(changes[3]["selection"], {"motor": "5133", "driver": "2130", "power": True})

        # The approval stays with run 002. The fresh candidates are not approved.
        rows = {row["run"]: row for row in runner.history(self.project)}
        self.assertEqual([r for r in rows if rows[r]["archive"]], ["002"])
        self.assertEqual(runner.approved_archive(self.project, "002", changed), self.project / "releases/v002.zip")
        with zipfile.ZipFile(self.project / "releases/v002.zip") as archive:
            listing = json.loads(archive.read("manifest.json"))
            for name, digest in listing.items():
                self.assertEqual(hashlib.sha256(archive.read(name)).hexdigest(), digest)
            # Only the selected geometry, and wiring that matches its netlist.
            steps = sorted(n for n in archive.namelist() if n.endswith(".step"))
            self.assertEqual(steps, ["source/extras/driver.step", "source/extras/motor.step",
                                     "source/extras/regulator.step"])
            self.assertEqual(archive.read("source/extras/driver.step"), SMALLER)
            nets = json.loads(archive.read("source/extras/netlist.json"))["nets"]
            rows = list(csv.reader(archive.read("connections.csv").decode().splitlines()))
            self.assertEqual(rows, skill_module("electronics").connections(nets))
            self.assertIn("driver.APHASE", {pin for pins in nets.values() for pin in pins})

        for target, reason in ((driver_job, "already undone"), (motor_job, "already undone"),
                               ("f" * 32, "Nothing to undo")):
            with self.subTest(reason=reason), self.assertRaisesRegex(Conflict, reason):
                self.submit("undo", base=self.candidate(), target=target)

    async def test_undo_is_refused_while_a_later_change_replaced_the_part(self):
        first, _ = await self.change("driver", "2135")
        await self.change("driver", "2130")
        before = self.state()
        with self.assertRaisesRegex(Conflict, "A later change replaced this part"):
            self.submit("undo", base=self.candidate(), target=first)
        self.assertEqual(self.state(), before)

    async def test_a_stale_second_tab_changes_nothing(self):
        stale = self.candidate()
        job, event = await self.change("driver", "2135")
        before = self.state()
        for operation, prompt, part, target in (("revise", "5135", "", ""), ("revise", "2130", "driver", ""),
                                                ("undo", "", "", job)):
            with self.subTest(operation=operation, prompt=prompt), self.assertRaisesRegex(Conflict, "Refresh"):
                self.submit(operation, prompt, stale, target, part)
        self.assertEqual(self.state(), before)
        self.assertEqual(len(self.jobs.db.execute("SELECT * FROM commands").fetchall()), 2)

    async def test_a_corrupted_step_is_refused_before_it_is_used(self):
        before, base = self.state(), self.candidate()
        board = self.project.parent / "boards/driver-2135.step"
        board.write_bytes(b"corrupted")
        with self.assertRaisesRegex(Conflict, "Driver model unavailable"):
            self.submit("revise", "2135", base, part="driver")
        board.write_bytes(SMALLER)
        motor = self.project / "extras/motor.step"
        motor.write_bytes(b"corrupted")
        with self.assertRaisesRegex(Conflict, "Drive inputs changed"):
            self.submit("revise", "5135", base)
        motor.write_bytes(MODELS["motor"])
        self.assertEqual(self.state(), before)

        # Edited after admission, before the job runs: checked again under the lock, never overwritten.
        job = self.submit("revise", "2135", base, part="driver")
        (self.project / "extras/driver.step").write_bytes(b"edited")
        self.assertEqual((await self.finish(job)).state, "failed")
        self.assertEqual((self.project / "extras/driver.step").read_bytes(), b"edited")
        files, session, _ = self.state()
        self.assertEqual({k: v for k, v in files.items() if k != "extras/driver.step"},
                         {k: v for k, v in before[0].items() if k != "extras/driver.step"})
        self.assertEqual(session, before[1])
        self.assertEqual(self.builds.started, 1)

    async def test_cancel_during_generation_then_reopen_and_resume(self):
        self.builds.gate = asyncio.Event()
        job = self.submit("revise", "2135", self.candidate(), part="driver")
        while not self.builds.started > 1:
            await asyncio.sleep(0.01)
        self.submit("stop", target=job)
        self.assertEqual((await self.finish(job)).state, "interrupted")
        # Nothing was published, and the review still shows the first run.
        self.assertEqual(sorted(p.name for p in (self.project / "runs").iterdir()), [".staging", "001"])
        self.assertEqual(runner.history(self.project)[0]["candidate"], self.first)
        self.assertEqual(store.session(self.project)["change"]["to"], "2135")

        self.builds.gate = None
        reopened = self.open_jobs()
        reopened.recover()
        self.assertEqual(reopened.status(job).state, "interrupted")
        resume = self.submit("resume", target=job, jobs=reopened)
        self.assert_matches(await self.finish(resume, reopened), "5133", "2135")
        self.assertFalse((self.project / "runs/.staging").exists())
        self.assertEqual(store.session(self.project)["changes"][-1]["status"], "completed")

    async def test_reopen_after_a_partial_write_converges(self):
        original = reference_drive.apply_change

        def interrupted(project, state):
            # Killed after switching the driver geometry, before the plan and wiring.
            store.write(project / "extras/driver.step", reference_drive.cached_driver(project, state["driver"]))
            raise asyncio.CancelledError

        job = self.submit("revise", "2135", self.candidate(), part="driver")
        with patch.object(reference_drive, "apply_change", interrupted):
            await self.finish(job)
        with self.jobs.db:  # As if the process died: the journal still says it is running
            self.jobs.db.execute("DELETE FROM events WHERE state = 'interrupted'")
        self.assertEqual((self.project / "extras/driver.step").read_bytes(), SMALLER)
        reopened = self.open_jobs()
        reopened.recover()
        self.assertEqual(reopened.status(job).message, "Checkpoint saved. Resume to continue.")
        with patch.object(reference_drive, "apply_change", original):
            resume = self.submit("resume", target=job, jobs=reopened)
            self.assert_matches(await self.finish(resume, reopened), "5133", "2135")

    async def test_a_write_error_part_way_keeps_the_change_resumable(self):
        original = reference_drive.apply_change

        def full(project, state):
            store.write(project / "extras/driver.step", reference_drive.cached_driver(project, state["driver"]))
            raise OSError("No space left on device")

        job = self.submit("revise", "2135", self.candidate(), part="driver")
        with patch.object(reference_drive, "apply_change", full):
            event = await self.finish(job)
        self.assertEqual((event.state, event.message),
                         ("interrupted", "Inputs partly replaced. Resume to finish the change."))
        self.assertEqual(store.session(self.project)["change"]["to"], "2135")
        with patch.object(reference_drive, "apply_change", original):
            self.assert_matches(await self.finish(self.submit("resume", target=job)), "5133", "2135")

    async def test_a_failed_rebuild_stays_inspectable_and_can_be_undone(self):
        self.builds.fail = lambda plan: ("driver to controller measured 4.77 mm (min 5 mm)"
                                         if plan["parameters"].get("driver_x") == 24.27 else None)
        job, event = await self.change("driver", "2135")
        self.assertEqual(event.state, "failed")
        failed = runner.snapshot(self.project)
        self.assertEqual((failed.run.name, failed.status, failed.candidate), ("002", "failed", None))
        self.assertTrue((failed.run / "attempt.json").is_file())
        session = store.session(self.project)
        self.assertEqual((session["phase"], session["driver"]), ("done", "2135"))
        self.assertEqual(session["changes"][-1]["status"], "failed")
        # The run it started from is still the version to change from or return to.
        self.assertEqual(self.candidate(), self.first)
        self.assertEqual(reference_drive.propose(self.project, self.first, "2130")["status"], "ready")

        event = await self.finish(self.submit("undo", base=self.first, target=job))
        self.assert_matches(event, "5133", "2130")
        self.assertEqual(inputs(self.project / "runs/003/source"), inputs(self.project / "runs/001/source"))
        await workflow.approve(self.project, runner.snapshot(self.project).candidate, lambda _: None)

    async def test_a_build_that_never_started_keeps_its_inputs_and_can_be_undone(self):
        async def unavailable(*args, **kwargs):
            raise RuntimeError("Could not launch CAD helper")

        with patch.object(runner, "run", unavailable):
            job, event = await self.change("motor", "5135")
        self.assertEqual(event.state, "failed")
        session = store.session(self.project)
        self.assertEqual((session["phase"], session["motor"]), ("done", "5135"))
        self.assertEqual(inputs(self.project), self.fresh("5135", "2130"))
        self.assertEqual(self.candidate(), self.first)
        self.assert_matches(await self.finish(self.submit("undo", base=self.first, target=job)), "5133", "2130")

    async def test_a_refused_edit_before_any_write_restores_the_selection(self):
        def refused(project, state):
            raise ValueError("Changed drive inputs")

        with patch.object(reference_drive, "apply_change", refused):
            job, event = await self.change("motor", "5135")
        self.assertEqual(event.state, "failed")
        session = store.session(self.project)
        self.assertEqual((session["phase"], session["motor"]), ("done", "5133"))
        self.assertEqual(runner.snapshot(self.project).candidate, self.first)
        with self.assertRaisesRegex(Conflict, "Nothing to undo"):
            self.submit("undo", base=self.first, target=job)

    async def test_the_change_table_holds(self):
        """A driver keeps the motors, wheel commands and target. Motors keep the driver and target."""
        files = {key: json.loads(reference_drive.inputs(motor, True, board)["plan.json"])
                 for key, (motor, board) in {"base": ("5133", "2130"), "driver": ("5133", "2135"),
                                             "motor": ("5135", "2130")}.items()}
        self.assertEqual(reference_drive.preserved(files["base"], files["driver"], "driver"), [])
        self.assertEqual(reference_drive.preserved(files["base"], files["motor"], "motor"), [])
        self.assertEqual(reference_drive.preserved(files["base"], files["motor"], "driver"),
                         ["motor selection", "wheel commands"])
        self.assertEqual(reference_drive.preserved(files["base"], files["driver"], "motor"), ["driver selection"])
        moved = json.loads(json.dumps(files["driver"]))
        moved["motion"]["target"]["tolerance"] = 2
        with patch.object(reference_drive, "inputs", return_value={"plan.json": json.dumps(moved)}):
            with self.assertRaisesRegex(Conflict, "would also change the target and tolerance"):
                Doodle.check_preserved(self.project, self.first, store.session(self.project), "driver", "2135")


class StudioUndoTests(unittest.TestCase):
    """The same flow through the Studio transport: change, undo, a stale tab and a failed change."""

    def setUp(self):
        import time

        from mango.studio_jobs import managed
        from test_studio_jobs import api

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        cad = root / "cad"
        cad.mkdir()
        (cad / "driver.step").write_bytes(MODELS["driver"])
        (cad / "driver-2135.step").write_bytes(SMALLER)
        self.enterContext(patch.object(reference_drive, "catalog", side_effect=fixture))
        self.enterContext(patch.object(reference_drive, "driver", side_effect=lambda n: fixture(board=n)["driver"]))
        self.enterContext(patch.object(reference_drive, "load_models", side_effect=models))
        self.enterContext(patch("mango.drive.vendor_bytes", side_effect=lambda path, part: path.read_bytes()))
        self.builds = Builds(runner.run)
        self.enterContext(patch.object(runner, "run", self.builds))
        self.trial = self.enterContext(managed(root=root / "studio", cad_dir=cad, power=True))
        self.project = self.trial.project
        self.call = self.enterContext(api(self.project, self.trial))
        self.time = time
        self.requests = 0
        self.assertEqual(self.finish(self.post({}))["state"], "completed")

    def post(self, body):
        self.requests += 1
        status, data = self.call("jobs", {"request": f"r{self.requests}", **body})
        return data["job"] if status == 202 else status

    def finish(self, job):
        for _ in range(500):
            event = self.call(f"jobs/{job}")[1]
            if event["state"] in {"completed", "failed", "interrupted"}:
                return event
            self.time.sleep(0.02)
        self.fail("Job did not finish")

    def candidate(self):
        return Doodle().candidate(self.project)

    def test_change_then_undo_through_studio(self):
        first = self.candidate()
        gate = self.builds.gate = asyncio.Event()
        job = self.post({"driver": "2135", "base": first})
        while self.builds.started < 2:
            self.time.sleep(0.02)
        # While it rebuilds, Studio is told what changes, so it can keep run 001 on screen.
        session = self.call("jobs/session")[1]
        self.assertEqual(session["pending"], {"operation": "revise", "part": "driver", "from": "2130", "to": "2135",
                                              "base": first})
        self.assertEqual(self.call("latest/summary")[1]["candidate"], first)
        self.trial.loop.call_soon_threadsafe(gate.set)
        self.assertEqual(self.finish(job)["run"], "002")
        self.builds.gate = None
        changed = self.candidate()
        session = self.call("jobs/session")[1]
        self.assertNotIn("pending", session)
        self.assertEqual(session["change"], {"job": job, "operation": "revise", "part": "driver", "from": "2130",
                                             "to": "2135", "base": first, "run": "002", "status": "completed",
                                             "undo": changed})
        # A second tab still showing run 001 is refused, and nothing starts.
        for body in ({"motor": "5135", "base": first}, {"undo": job, "base": first}):
            self.assertEqual(self.post(body), 409)
        for body in ({"undo": "job", "base": changed}, {"undo": job}, {"undo": job, "base": changed, "part": "x"}):
            self.assertEqual(self.post(body), 400)
        undo = self.post({"undo": job, "base": changed})
        self.assertEqual(self.finish(undo)["run"], "003")
        self.assertEqual(inputs(self.project / "runs/003/source"), inputs(self.project / "runs/001/source"))
        self.assertEqual(self.post({"undo": job, "base": self.candidate()}), 409)
        change = self.call("jobs/session")[1]["change"]
        self.assertEqual((change["operation"], change["from"], change["to"], change["base"], change["undo"]),
                         ("undo", "2135", "2130", changed, None))

    def test_a_failed_change_offers_undo_from_its_base(self):
        first = self.candidate()
        self.builds.fail = lambda plan: "driver far" if plan["parameters"].get("driver_x") == 24.27 else None
        job = self.post({"driver": "2135", "base": first})
        self.assertEqual(self.finish(job)["state"], "failed")
        change = self.call("jobs/session")[1]["change"]
        self.assertEqual((change["status"], change["run"], change["undo"]), ("failed", "002", first))
        self.assertEqual(self.call("attempts")[1][0]["id"], "002")
        self.assertEqual(self.call("jobs/proposal/driver/2130")[1]["base"], first)
        self.assertEqual(self.finish(self.post({"undo": job, "base": first}))["run"], "003")
        self.assertEqual(runner.snapshot(self.project).candidate.split("-")[0], "003")
        self.assertEqual(self.call("jobs/session")[1]["change"]["status"], "completed")


if __name__ == "__main__":
    unittest.main()
