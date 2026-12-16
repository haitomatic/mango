"""Full CAD parity for a generated inspection cart. No provider or vendor files required."""
import io
import json
import sys
from zipfile import ZipFile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mango import board_change, drive, measurements, proposal, runner, studio_release, workflow
from mango.design_jobs import Design
from mango.jobs import Command, Conflict, Jobs
from test_inspection_cart import BRIEF, reply
with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1]), *sys.path]):
    from tools.change_parity import compare


def compact_cart():
    """Independent expected reply for the small carrier, including terminal order."""
    data = reply()
    data["geometry"]["bridge"]["steps"][0].update(at=[-18, 12, 27.408], size=[10.16, 17.78, 2.816])
    group = data["circuit"]
    pins = {"GND": "ground", "VIN": "traction", "VCC": "logic", "MODE": "logic",
            "APHASE": "port_dir", "AENABLE": "port_pwm", "BPHASE": "starboard_dir",
            "BENABLE": "starboard_pwm", "AOUT1": "port_plus", "AOUT2": "port_minus",
            "BOUT1": "starboard_plus", "BOUT2": "starboard_minus"}
    row = next(r for r in group["components"]["components"] if r["id"] == "bridge")
    row.update(name="Pololu 2135 DRV8835", part_number="2135",
               pins=[{"id": pin, "function": net} for pin, net in pins.items()])
    board = drive.driver("2135")
    group["components"]["sources"].extend([
        {"id": "pololu_2135", "kind": "datasheet", "date": "2026-12-13", "url": board["specs"],
         "rights": "Manufacturer specifications, linked only"},
        {"id": "pololu_2135_cad", "kind": "measurement", "date": "2026-12-13",
         "method": f"STEP bounds from {board['cad']} SHA256 {board['step_sha256']}"},
    ])
    row["properties"] = {
        "size": {"value": [10.16, 17.78, 2.816], "unit": "mm", "source": "pololu_2135_cad"},
        "mass": {"value": 0.5, "unit": "g", "source": "pololu_2135"},
        "voltage": {"min": 1.5, "max": 11, "unit": "V", "source": "pololu_2135"},
        "continuous_current": {"value": 1.2, "unit": "A", "source": "pololu_2135"},
        "peak_current": {"value": 1.5, "unit": "A", "source": "pololu_2135"},
    }
    nets = group["netlist"]["nets"]
    nets["logic"].extend(["bridge.VCC", "bridge.MODE"])
    for pin in ("APHASE", "AENABLE", "BPHASE", "BENABLE"):
        nets[pins[pin]][1] = "bridge." + pin
    return data


class BoardChangeTests(unittest.IsolatedAsyncioTestCase):
    async def test_swap_and_undo_match_fresh_builds(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        project = root / "cart"
        project.mkdir()
        self.enterContext(patch.object(workflow.providers, "installed", return_value=["codex"]))
        generate = self.enterContext(patch.object(workflow.providers, "generate",
                                                side_effect=[json.dumps(reply()), json.dumps(compact_cart())]))
        jobs = Jobs("p", project, root / "jobs.db", Design("codex"))
        self.addCleanup(jobs.db.close)

        async def build(command):
            job = jobs.submit(command)
            await jobs.tasks[job]
            self.assertEqual(jobs.status(job).state, "completed", jobs.status(job))
            return runner.snapshot(project), job

        line = "Cart (outer dimensions 100 × 50 × 25 mm)."
        brief = BRIEF + "\n" + line
        record = {"line": line, "meaning": "Cart", "dimensions_mm": [100, 50, 25],
                  "source": {"kind": "STEP", "sha256": "a" * 64, "bounds_mm": [100, 50, 25]}}
        records = json.dumps([record])
        name, text = measurements.document(records, 1)
        first, _ = await build(Command("p", "start", "create", brief, measurements=records))
        self.assertEqual(board_change.choices(project, workflow.session(project)), {"bridge": "2130"})
        change = Command("p", "swap", "swap", "2135", first.candidate, part="bridge")
        base = proposal.load(project, first.candidate)
        slot = base.slots["bridge"]
        base.nets.pop("logic")
        check, output = board_change.replacement(base, base.recipe, slot, "2135")
        self.assertIsNone(output)
        self.assertEqual(check["status"], "blocked")
        base.recipe["bridge"]["steps"].append({"shape": "box"})
        with self.assertRaisesRegex(ValueError, "custom"):
            board_change.replacement(base, base.recipe, slot, "2135")
        second, job = await build(change)
        self.assertEqual(jobs.submit(change), job)
        # Simulate a process exit between the CAD helper publishing and the conversation save.
        state = workflow.session(project)
        entry = state["replies"].pop("2")
        workflow.write_session(project, {**state, "phase": "build"})
        with workflow.locks.hold(project):
            self.assertEqual(Design().recover(project, job), second.run.name)
        self.assertEqual(workflow.session(project)["replies"]["2"], entry)
        with self.assertRaises(Conflict):
            jobs.submit(Command("p", "stale", "swap", "2130", first.candidate, part="bridge"))
        approved = await workflow.approve(project, second.candidate, emit=lambda _: None)
        bundle = studio_release.verified_bundle(approved)
        with ZipFile(io.BytesIO(bundle)) as archive:
            self.assertIn(b"2135", archive.read("quantities.csv"))
            self.assertIn(b"bridge,APHASE", archive.read("connections.csv"))
            self.assertNotIn(b"bridge,AIN1", archive.read("connections.csv"))
            self.assertEqual(archive.read("assembly.step"), (second.run / "assembly.step").read_bytes())
        third, _ = await build(Command("p", "undo", "undo", base=second.candidate, target=job))
        self.assertEqual(generate.await_count, 1)
        self.assertEqual(compare(third.run, first.run), [])
        for version in (first, second, third):
            self.assertEqual((version.run / "source" / name).read_text(), text)
        self.assertIsNone(third.archive)
        restored = await workflow.approve(project, third.candidate, emit=lambda _: None)
        with ZipFile(io.BytesIO(studio_release.verified_bundle(restored))) as archive:
            self.assertEqual(json.loads(archive.read("approval.json"))["candidate"], third.candidate)
        self.assertEqual(approved.archive.read_bytes(), bundle)
        with self.assertRaises(Conflict):
            jobs.submit(Command("p", "again", "undo", base=third.candidate, target=job))
        path = project / "extras/netlist.json"
        path.write_text("external edit")
        with self.assertRaises(Conflict):
            jobs.submit(Command("p", "edited", "swap", "2135", third.candidate, part="bridge"))
        self.assertEqual(path.read_text(), "external edit")
        fresh = workflow.begin(brief, "codex", destination=root / "fresh")
        (fresh / "extras").mkdir(exist_ok=True)
        workflow.write(fresh / name, text)
        expected = await workflow.resume(fresh, emit=lambda _: None)
        self.assertEqual(compare(second.run, expected.run), [])
