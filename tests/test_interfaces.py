import copy
import hashlib
import json
import re
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from mango import DOODLE, drive, interfaces, reference_drive, skill_module, workflow
from mango import project_store as store
from mango.interfaces import Incompatible, InterfaceError
from mango.studio_jobs import managed
from test_studio_jobs import api

FIXTURE = json.loads(Path(interfaces.__file__).with_name("doodle_interfaces.json").read_text(encoding="utf-8"))

# Origin of the STEP datum on the deck, and the controller GPIO driving each input.
BOARDS = {
    "2130": ((23.0, 14.0), {"AIN1": "GP2", "AIN2": "GP3", "BIN1": "GP4", "BIN2": "GP5"}),
    "2135": ((24.27, 15.27), {"APHASE": "GP2", "AENABLE": "GP3", "BPHASE": "GP4", "BENABLE": "GP5"}),
}

# Every generated Doodle Drive input for both motors, both drivers and both power profiles.
# Projects made before slots carry these exact files, and validate_drive compares against them.
LEGACY_INPUTS = "96ac75cdb3cd35c2fdb6c49977757590f5ffd9f5459f74671a9bedcc00d44b91"


def boxes(plan, records):
    """Measured part boxes for a Doodle Drive base run: the board where the plan puts it and the Pico envelope."""
    deck = 20 + plan["parameters"]["deck_rise"] + plan["parameters"]["deck_thickness"]
    number = next(r["part_number"] for r in records["components"] if r["id"] == "motor_driver")
    width, depth, height = drive.driver(number)["step_mm"]
    x, y = plan["parameters"].get("driver_x", 23), plan["parameters"].get("driver_y", 14)
    return {"driver": ((x, y, deck), (x + width, y + depth, deck + height)),
            "controller": ((-35.5, 13, deck), (19.5, 35, deck + 8))}


def record_base(project, number="001"):
    """Record the project's current inputs as a reviewed run, as a build leaves it. Returns the candidate ID."""
    from mango import studio

    run = project / "runs" / number
    plan = json.loads((project / "plan.json").read_text(encoding="utf-8"))
    records = json.loads((project / "components.json").read_text(encoding="utf-8"))
    meshes = [{"id": key, "points": [list(low), list(high)], "faces": []}
              for key, (low, high) in boxes(plan, records).items()]
    payloads = {
        "report.json": json.dumps({"format_version": 1, "status": "review", "checks": []}).encode(),
        "preview.html": studio.MODEL_TAG + json.dumps({"origin_mm": [0, 0, 0], "meshes": meshes}).encode()
        + b"</script>",
    }
    for name in ("intent.txt", "plan.json", "model.py", "guide.md", "components.json", "extras"):
        for path in store.iter_files(project / name):
            payloads["source/" + path.relative_to(project).as_posix()] = path.read_bytes()
    for name, data in payloads.items():
        (run / name).parent.mkdir(parents=True, exist_ok=True)
        (run / name).write_bytes(data)
    listing = json.dumps({k: hashlib.sha256(v).hexdigest() for k, v in sorted(payloads.items())}).encode()
    (run / "manifest.json").write_bytes(listing)
    return f"{number}-{hashlib.sha256(listing).hexdigest()[:12]}"


def board(number, **changes):
    return interfaces.part({**drive.driver(number), **changes})


def document(**changes):
    data = copy.deepcopy(FIXTURE)
    data["slots"][0].update(changes)
    return data


class ResolutionTests(unittest.TestCase):
    def test_both_boards_reproduce_origins_and_every_pin(self):
        electrical = skill_module("electronics")
        slot = interfaces.doodle()["driver"]
        model = (DOODLE / "model.py").read_text(encoding="utf-8")
        default = re.search(r'get\("driver_x", ([\d.]+)\), params\.get\("driver_y", ([\d.]+)\)', model)
        self.assertEqual(BOARDS["2130"][0], tuple(float(v) for v in default.groups()))
        for number, (origin, controls) in BOARDS.items():
            placed = interfaces.resolve(slot, board(number))
            self.assertEqual((placed.instance, placed.number, placed.rotation), ("driver", number, 0))
            self.assertEqual(placed.origin, origin)
            self.assertEqual(placed.mounting, "unverified")
            self.assertEqual(placed.clearances, (("controller", 3.5, "R2"),))
            for profile in (electrical.PROFILE, electrical.POWER):
                with self.subTest(board=number, profile=profile):
                    pins = [(pin["id"], pin["function"]) for pin in electrical.pins("driver", profile, number)]
                    self.assertEqual(list(placed.pins), pins)
                    nets = electrical.template(profile, number)["nets"]
                    endpoints = {e for net in nets.values() for e in net if e.startswith("driver.")}
                    self.assertEqual(endpoints, {f"driver.{terminal}" for terminal, _ in placed.pins})
                    for terminal, net in placed.pins:
                        self.assertIn(f"driver.{terminal}", nets[net])
                    sources = {terminal: nets[net][0].removeprefix("controller.")
                               for terminal, net in placed.pins if nets[net][0].startswith("controller.GP")}
                    self.assertEqual(sources, controls)

    def test_fresh_drive_plans_check_both_boards_against_original_requirements(self):
        original = json.loads((DOODLE / "plan.json").read_text())
        for number, (origin, _) in BOARDS.items():
            for motor in ("5133", "5135"):
                for power in (False, True):
                    with self.subTest(board=number, motor=motor, power=power):
                        files = reference_drive.inputs(motor, power, number)
                        plan = json.loads(files["plan.json"])
                        self.assertEqual(reference_drive.requirements(plan), reference_drive.requirements(original))
                        self.assertEqual(tuple(plan["parameters"][f"driver_{axis}"] for axis in "xy"), origin)
                        self.assertEqual([c for c in plan["checks"] if c["id"] == "driver_clearance"], [
                            dict(id="driver_clearance", kind="gap", requirement="R2",
                                 a="driver", b="controller", min=3.5)])
                        self.assertEqual("extras/motion-load.json" in files, power)

    def test_generated_inputs_are_unchanged_for_existing_projects(self):
        digests = {
            f"{motor}-{number}-{int(power)}": {
                name: hashlib.sha256(text.encode()).hexdigest()
                for name, text in sorted(reference_drive.inputs(motor, power, number, version=1).items())
            }
            for motor in drive.motor_numbers() for number in BOARDS for power in (False, True)
        }
        self.assertEqual(len(digests), 8)
        combined = hashlib.sha256(json.dumps(digests, sort_keys=True).encode()).hexdigest()
        self.assertEqual(
            combined, LEGACY_INPUTS,
            "Generated drive inputs changed. Existing projects would no longer validate. Migrate them first.",
        )

    def test_renamed_fixture_and_instances_resolve_the_same(self):
        data = document(id="motor_board", frame="plate", clearances=[{"to": "mcu", "min": 3.5, "requirement": "R7"}])
        data["frames"] = {"plate": "Bench cart plate, top face"}
        slot = data["slots"][0]
        slot["signals"] = {role: "bench_" + net for role, net in slot["signals"].items()}
        renamed = interfaces.bind(interfaces.slots(data), {"name": "Bench Cart", "requirements": [
            {"id": "R2"}, {"id": "R7"}], "parts": [
            {"id": "mcu"}, {"id": "motor_board"}]})["motor_board"]
        original = interfaces.doodle()["driver"]
        for number in BOARDS:
            with self.subTest(board=number):
                before = interfaces.resolve(original, board(number))
                after = interfaces.resolve(renamed, board(number))
                self.assertEqual(after.instance, "motor_board")
                self.assertEqual(after.origin, before.origin)
                self.assertEqual(after.pins, tuple((t, "bench_" + net) for t, net in before.pins))
                self.assertEqual(after.clearances, (("mcu", 3.5, "R7"),))
        doodle = json.loads((DOODLE / "plan.json").read_text(encoding="utf-8"))
        with self.assertRaisesRegex(InterfaceError, "motor_board, which is not a part"):
            interfaces.bind({"motor_board": renamed}, doodle)
        # The same slot on another deck moves with its datum.
        moved = interfaces.slots(document(datum=[0, -5]))["driver"]
        self.assertEqual(interfaces.resolve(moved, board("2130")).origin, (-6.35, -15.16))

    def test_rotations_are_tried_in_declared_order(self):
        wide = [20.32, 12.7, 3.375]
        with self.assertRaisesRegex(Incompatible, "2130 is 12.7 × 20.32 × 3.3748 mm and does not fit slot driver"):
            interfaces.resolve(interfaces.slots(document(volume=wide))["driver"], board("2130"))
        turned = interfaces.resolve(interfaces.slots(document(volume=wide, rotations=[0, 90]))["driver"], board("2130"))
        # Turned 90 degrees, the board spans x 19.19 to 39.51 and y 17.81 to 30.51 mm around the datum.
        self.assertEqual((turned.rotation, turned.origin), (90, (39.51, 17.81)))
        square = document(volume=[20.32, 20.32, 3.375], rotations=[270, 0])
        self.assertEqual(interfaces.resolve(interfaces.slots(square)["driver"], board("2135")).rotation, 270)

    def test_mounting_holes_are_verified_only_when_both_are_recorded(self):
        slot = interfaces.slots(document(mounting_holes=[[24, 15], [34.7, 33.32]]))["driver"]
        self.assertEqual(interfaces.resolve(slot, board("2130")).mounting, "unverified")
        holes = [[1, 1], [11.7, 19.32]]
        self.assertEqual(interfaces.resolve(slot, board("2130", mounting_holes=holes)).mounting, "aligned")
        shifted = [[1, 1], [11.7, 18.8]]
        self.assertEqual(interfaces.resolve(slot, board("2130", mounting_holes=shifted)).mounting, "misaligned")

    def test_incompatible_parts_name_the_first_reason(self):
        slot = interfaces.doodle()["driver"]
        for changes, reason in (
            ({"step_mm": [13, 18, 3]}, "does not fit slot driver"),
            ({"step_mm": [12.7, 20.32, 3.4]}, "does not fit slot driver"),
            ({"terminals": {**drive.driver("2130")["terminals"], "NSLEEP": "sleep"}}, "no sleep signal for 2130 NSLEEP"),
            ({"terminals": {"GND": "return", "VIN": "motor_supply", "AIN1": "a.control_1", "AIN2": "a.control_2",
                            "AOUT1": "a.output_1", "AOUT2": "a.output_2"}}, "no terminal for b.control_1"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(Incompatible, reason):
                interfaces.resolve(slot, board("2130", **changes))
        self.assertEqual([b["number"] for b in reference_drive.offered()], ["2130", "2135"])


class DocumentTests(unittest.TestCase):
    def test_invalid_documents_are_rejected(self):
        text = json.dumps(FIXTURE)
        duplicate_slot = copy.deepcopy(FIXTURE)
        duplicate_slot["slots"].append(copy.deepcopy(FIXTURE["slots"][0]))
        for data, reason in (
            (duplicate_slot, "Duplicate slot ID driver"),
            ({**FIXTURE, "units": "in"}, "use mm, not 'in'"),
            ({**FIXTURE, "format_version": 2}, "Unsupported interface format 2"),
            ({**FIXTURE, "format_version": True}, "Unsupported interface format True"),
            ({**FIXTURE, "project": "Doodle"}, "Unexpected interface fields"),
            (document(frame="deck"), "undeclared frame"),
            (document(frame=[]), "undeclared frame"),
            (document(controls=[{}]), "controls"),
            (document(optional=[[]]), "optional roles"),
            (document(rotations=[[90]]), "rotations"),
            (document(rotations=[45]), "rotations"),
            (document(rotations=[0, 0]), "rotations"),
            (document(volume=[12.7, 0, 3]), "positive"),
            (document(datum=[29.35]), "datum needs 2 numbers"),
            (document(clearances=[{"to": "driver", "min": 1, "requirement": "R2"}]), "clearances"),
            (document(optional=["sleep"]), "optional roles"),
            (document(signals={"Return": "return"}), "signals map roles"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(InterfaceError, reason):
                interfaces.slots(data)
        for duplicate in (
            text.replace('"units": "mm"', '"units": "mm", "units": "mm"'),
            text.replace('"return": "return"', '"return": "return", "return": "ground"'),
        ):
            with self.assertRaisesRegex(InterfaceError, "Duplicate ID"):
                interfaces.load(duplicate)
        with self.assertRaisesRegex(InterfaceError, "not valid JSON"):
            interfaces.load(text[:-2])
        with self.assertRaisesRegex(InterfaceError, "STEP datum"):
            board("2130", step_datum="centre")
        self.assertEqual(list(interfaces.load(text)), ["driver"])


class JobBoundaryTests(unittest.TestCase):
    def setUp(self):
        from mango.doodle_jobs import Doodle
        from mango.jobs import Command

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        models = {key: key.encode() for key in ("motor", "driver")}

        def fixture(number="5133", *, board="2130"):
            data = drive.catalog(number, board=board)
            data["driver"]["step_sha256"] = hashlib.sha256(b"driver" if board == "2130" else b"2135").hexdigest()
            data["motor"]["step_sha256"] = hashlib.sha256(b"motor").hexdigest()
            return data

        self.enterContext(patch.object(reference_drive, "catalog", side_effect=fixture))
        self.enterContext(patch.object(reference_drive, "driver", side_effect=lambda n: fixture(board=n)["driver"]))
        self.enterContext(patch.object(reference_drive, "load_models", return_value=models))
        self.project = workflow.demo(root / "drive", cad_dir=root)
        store.write_session(self.project, {**store.session(self.project), "phase": "done"})
        (root / "boards").mkdir()
        (root / "boards" / "driver-2135.step").write_bytes(b"2135")
        self.adapter = Doodle()
        self.command = Command("project", "first", "revise", "2135", record_base(self.project), part="driver")

    def files(self):
        return {p: p.read_bytes() for p in sorted(self.project.rglob("*")) if p.is_file()}

    def test_changes_need_a_declared_slot_that_fits(self):
        from mango.jobs import Conflict

        before = self.files()
        self.adapter.validate(self.project, self.command)
        for command, reason in (
            (replace(self.command, part="marker"), "no declared slot"),
            (replace(self.command, part="controller"), "no declared slot"),
            (replace(self.command, prompt="2130"), "Choose another driver"),
            (replace(self.command, prompt="2136"), "Unsupported driver"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(Conflict, reason):
                self.adapter.validate(self.project, command)
        oversized = {**drive.driver("2135"), "step_mm": [13, 21, 3]}
        with patch.object(reference_drive, "driver", return_value=oversized):
            with self.assertRaisesRegex(Conflict, "does not fit"):
                self.adapter.validate(self.project, self.command)
        for base in ("base", "001-" + "0" * 12):
            with self.assertRaisesRegex(Conflict, "Refresh the candidate"):
                self.adapter.validate(self.project, replace(self.command, base=base))
        self.assertEqual(self.files(), before)

    def test_invalid_slot_documents_stop_before_a_job(self):
        from mango.jobs import Conflict

        before = self.files()
        for data, reason in (
            ({**FIXTURE, "units": "in"}, "use mm"),
            ({**FIXTURE, "format_version": 2}, "Unsupported interface format 2"),
            ({**FIXTURE, "slots": FIXTURE["slots"] * 2}, "Duplicate slot ID"),
            (document(id="board"), "board, which is not a part of this plan"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(Conflict, reason):
                with patch("mango.interfaces.doodle", lambda: interfaces.slots(data)):
                    self.adapter.validate(self.project, self.command)
        self.assertEqual(self.files(), before)


class LegacyProjectTests(unittest.TestCase):
    def test_project_without_a_slot_offers_no_component_change(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with managed(root=root) as trial, api(trial.project, trial) as call:
            before = (trial.project / "plan.json").read_bytes()
            self.assertEqual(call("")[0], 200)
            session = call("jobs/session")[1]
            self.assertFalse({"motors", "drivers"} & session.keys())
            for body in ({"driver": "2135"}, {"motor": "5135"}):
                status, _ = call("jobs", {"request": "swap", "base": "001-" + "a" * 12, **body})
                self.assertEqual(status, 409)
            self.assertEqual((trial.project / "plan.json").read_bytes(), before)
            with sqlite3.connect(trial.workspace / "jobs.db") as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM commands").fetchone()[0], 0)
