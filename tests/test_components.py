"""M3.1: component records. Validation, checks against the plan and the solids, and Doodle's set."""

import contextlib
import copy
import importlib.util
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOODLE = ROOT / "examples/doodle"
SCRIPTS = ROOT / ".agents/skills/mango/scripts"
sys.path.append(str(SCRIPTS))
sys.path.append(str(DOODLE / "extras"))
spec = importlib.util.spec_from_file_location("skill_runner", SCRIPTS / "mango.py")
mango = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mango)  # The skill's helper, not the mango package

import build123d as cad
import components
import square

# Doodle's modeled envelopes. The checks read only bounding boxes, so boxes stand in for solids.
ENVELOPES = {
    "left_motor": (36, 12, 10),
    "right_motor": (36, 12, 10),
    "left_wheel": (8, 40, 40),
    "right_wheel": (8, 40, 40),
    "skid": (12, 12, 25),
    "battery": (48, 24, 12),
    "controller": (40, 22, 8),
    "marker": (10, 10, 92),
    "deck": (78, 84, 17.5),
}
SOLIDS = {key: cad.Box(*size) for key, size in ENVELOPES.items()}
MAKER = {
    "id": "maker",
    "kind": "datasheet",
    "date": "2026-12-13",
    "url": "https://example.com/m.pdf",
    "rights": "Link only",
}
BENCH = {"id": "bench", "kind": "measurement", "date": "2026-12-13", "method": "Calipers, three readings"}


def plan():
    return json.loads((DOODLE / "plan.json").read_text(encoding="utf-8"))


def records():
    return json.loads((DOODLE / "components.json").read_text(encoding="utf-8"))


def record(data, key):
    return next(item for item in data["components"] if item["id"] == key)


def rows(data, design=None):
    design = design or plan()
    checked = components.checks(components.validate(data, design), design, SOLIDS)
    return {row["id"]: row for row in checked}


def verified_motor(data):
    """Doodle's motor as a checked part: datasheet and bench values, a part number and a reviewer."""
    data["sources"] += [copy.deepcopy(MAKER), copy.deepcopy(BENCH)]
    motor = record(data, "drive_motor")
    motor.update(part_number="GM-12-360", revision="B", status="verified")
    motor["verified"] = {"by": "A. Reviewer", "date": "2026-12-14"}
    motor["properties"] = {
        "size": {"value": [35.6, 11.8, 9.8], "unit": "mm", "tolerance": 0.2, "source": "bench"},
        "counts_per_rev": {"value": 360, "unit": "count", "source": "maker"},
        "voltage": {"min": 3, "max": 6, "unit": "V", "source": "maker"},
        "stall_current": {"value": 800, "unit": "mA", "source": "maker"},
    }
    return motor


class DoodleTests(unittest.TestCase):
    def test_doodle_records_are_open_proposals(self):
        checked = rows(records())
        self.assertEqual(checked["component_deck"]["status"], "pass")
        self.assertEqual(checked["components"]["status"], "pass")
        self.assertEqual(
            checked["components"]["detail"],
            "14 records: 6 purchased, 1 printed, 5 consumable, 2 tool. 0 of 6 purchased verified. "
            "Every plan part has a record.",
        )
        opened = {key for key, row in checked.items() if row["status"] == "manual"}
        expected = {"drive_motor", "drive_wheel", "glide", "battery_pack", "controller", "marker"}
        self.assertEqual(opened, {f"component_{key}" for key in expected})
        motor = checked["component_drive_motor"]["detail"]
        self.assertIn("Proposed, not verified. No part number. Fits with 0.000 mm to spare.", motor)
        self.assertIn("Estimated: size, shaft_diameter, counts_per_rev.", motor)
        self.assertIn("Unknown: voltage, no_load_speed, stall_current, stall_torque, mass.", motor)

    def test_quantities_and_kinds(self):
        resolved = components.validate(records(), plan())
        quantity = {item["id"]: item["quantity"] for item in resolved["components"]}
        self.assertEqual(quantity["drive_motor"], 2)
        self.assertEqual(quantity["cable_tie"], 4)
        self.assertEqual(quantity["hookup_wire"], {"value": 600, "unit": "mm"})
        self.assertIsNone(quantity["glide_adhesive"])  # As needed
        self.assertEqual(quantity["calipers"], 1)
        lines = "\n".join(components.summary(resolved))
        tie = "| cable_tie · Cable tie, at most 2.5 mm wide | purchased | 4 | unknown | proposed "
        tie += "| not in CAD |"
        self.assertIn(tie, lines)
        self.assertIn("counts_per_rev 360 counts [plan]", lines)
        self.assertIn("width at most 2.5 mm [envelope]", lines)
        self.assertIn("- envelope · estimate, 2026-12-13: Space reserved in model.py.", lines)

    def test_values_convert_to_one_unit(self):
        data = records()
        verified_motor(data)
        motor = record(components.validate(data, plan()), "drive_motor")
        self.assertAlmostEqual(motor["properties"]["stall_current"]["value"], 0.8)
        self.assertEqual(motor["properties"]["voltage"]["min"], 3)


class RejectionTests(unittest.TestCase):
    """Malformed records stop the build before any CAD runs."""

    def test_rejections(self):
        def edit(key, **values):
            return lambda data: record(data, key).update(values)

        def value(key, name, raw):
            return lambda data: record(data, key)["properties"].__setitem__(name, raw)

        def source(**values):
            return lambda data: data["sources"].append({"id": "extra", "date": "2026-12-13", **values})

        cases = {
            "format 2, newer": lambda d: d.update(format_version=2),
            "needs format_version 1": lambda d: d.pop("format_version"),
            "unknown fields parts": lambda d: d.update(parts=[]),
            "needs at least one component": lambda d: d.update(components=[]),
            "Duplicate component id: DECK": lambda d: d["components"].append(
                {**record(d, "deck"), "id": "DECK"}
            ),
            "kind must be one of": edit("glide", kind="bought"),
            "unknown fields price": edit("glide", price=3),
            "needs text or null in part_number": edit("glide", part_number=""),
            "which plan.json does not have": edit("glide", parts=["skid", "wheelie"]),
            "Part battery belongs to both glide and battery_pack": edit("glide", parts=["skid", "battery"]),
            "Plan part deck is printed, but component deck is purchased": edit("deck", kind="purchased"),
            "plan part marker has no print_rotation_deg": edit("marker", kind="printed"),
            "counts its plan parts. Remove quantity": edit("drive_motor", quantity=2),
            "needs plan parts or a whole quantity": lambda d: record(d, "cable_tie").pop("quantity"),
            "needs a positive whole quantity": edit("cable_tie", quantity=2.5),
            "must be a whole number for a purchased item": edit(
                "cable_tie", quantity={"value": 1, "unit": "m"}
            ),
            "unit must be one of": edit("hookup_wire", quantity={"value": 1, "unit": "V"}),
            "Only purchased components are verified. marker is consumable": edit("marker", status="proposed"),
            "status must be proposed or verified": edit("glide", status="approved"),
            "is proposed but has verified details": edit("glide", verified={"by": "A", "date": "2026-12-13"}),
            "verified needs by": edit(
                "glide", status="verified", part_number="G1", verified={"date": "2026-12-13"}
            ),
            "is verified, so it needs a part_number": edit(
                "glide", status="verified", verified={"by": "A. Reviewer", "date": "2026-12-13"}
            ),
            "unknown property 'colour'": value("glide", "colour", None),
            "is a voltage. Use V or mV, not 'mA'. mA measures current": value(
                "battery_pack", "voltage", {"value": 6, "unit": "mA", "source": "plan"}
            ),
            "has min 9 above max 3. Swap them": value(
                "battery_pack", "voltage", {"min": 9, "max": 3, "unit": "V", "source": "plan"}
            ),
            "cites unknown source 'datasheet'": value(
                "glide", "mass", {"value": 3, "unit": "g", "source": "datasheet"}
            ),
            "needs a unit: g or kg": value("glide", "mass", {"value": 3, "source": "plan"}),
            "tolerance cannot be negative": value(
                "glide", "mass", {"value": 3, "unit": "g", "tolerance": -1, "source": "plan"}
            ),
            "mass cannot be negative": value("glide", "mass", {"value": -3, "unit": "g", "source": "plan"}),
            "size needs three lengths": value(
                "glide", "size", {"value": [12, 25], "unit": "mm", "source": "plan"}
            ),
            "takes value, or min and max": value(
                "glide", "mass", {"value": 3, "max": 4, "unit": "g", "source": "plan"}
            ),
            "Source extra needs rights": source(kind="datasheet", url="https://example.com"),
            "url must start with https://": source(kind="datasheet", url="example.com", rights="Link only"),
            "is not a calendar date": lambda d: d["sources"][0].update(date="2026-02-30"),
            "needs YYYY-MM-DD": lambda d: d["sources"][0].update(date="13 December 2026"),
            "Source extra needs method": source(kind="measurement"),
            "Source extra kind must be one of": source(kind="guess", note="A hunch"),
            "Duplicate drive_motor pin id: m1": lambda d: record(d, "drive_motor")["pins"].append(
                {"id": "m1", "function": "spare"}
            ),
            "pin X needs function": lambda d: record(d, "drive_motor")["pins"].append({"id": "X"}),
        }
        for message, change in cases.items():
            with self.subTest(message):
                data = records()
                change(data)
                with self.assertRaisesRegex(ValueError, message.replace(".", r"\.").replace("(", r"\(")):
                    components.validate(data, plan())


class CheckTests(unittest.TestCase):
    """A contradiction fails. Missing evidence stays unknown. Settled evidence passes."""

    def test_an_oversized_module_fails(self):
        data = records()
        record(data, "drive_motor")["properties"]["size"]["value"] = [39, 12, 10]
        row = rows(data)["component_drive_motor"]
        self.assertEqual(row["status"], "fail")
        self.assertIn("left_motor is modeled 36.000 mm where the part measures 39 mm.", row["detail"])
        self.assertIn("right_motor is modeled 36.000 mm", row["detail"])
        self.assertEqual(row["value"], -3)

    def test_an_uncertain_fit_stays_open(self):
        data = records()
        size = record(data, "drive_motor")["properties"]["size"]
        size.update(value=[36.1, 12, 10], tolerance=0.2)
        row = rows(data)["component_drive_motor"]
        self.assertEqual(row["status"], "manual")
        self.assertIn("left_motor may be too small: 36.000 mm modeled for 36.1 ± 0.2 mm.", row["detail"])
        size.update(value=[36.005, 12, 10], tolerance=0)  # Within measurement noise
        self.assertNotIn("too small", rows(data)["component_drive_motor"]["detail"])

    def test_a_replacement_wheel_contradicts_the_drive(self):
        data = records()
        wheel = record(data, "drive_wheel")["properties"]
        wheel["diameter"]["value"] = 42
        detail = rows(data)["component_drive_wheel"]["detail"]
        self.assertIn("its diameter 42 mm differs from the drive's wheel_diameter 40 mm", detail)
        self.assertIn("left_wheel is modeled 40.000 mm where the part measures 42 mm", detail)
        wheel["diameter"]["tolerance"] = 2.5  # An unmeasured wheel cannot contradict
        self.assertEqual(rows(data)["component_drive_wheel"]["status"], "manual")

    def test_encoder_counts_must_match_the_actuators(self):
        data = records()
        record(data, "drive_motor")["properties"]["counts_per_rev"]["value"] = 1440
        row = rows(data)["component_drive_motor"]
        self.assertEqual(row["status"], "fail")
        expected = "it gives 1440 counts per revolution where left_drive and right_drive declare 360"
        self.assertIn(expected, row["detail"])

    def test_missing_evidence_stays_unknown(self):
        data = records()
        wheel = record(data, "drive_wheel")
        del wheel["properties"]["diameter"]
        row = rows(data)["component_drive_wheel"]
        self.assertEqual(row["status"], "manual")
        self.assertIn("Unknown: size, diameter.", row["detail"])
        del record(data, "drive_motor")["properties"]["counts_per_rev"]
        unknown = "Unknown: voltage, no_load_speed, stall_current, stall_torque, mass, counts_per_rev."
        self.assertIn(unknown, rows(data)["component_drive_motor"]["detail"])

    def test_a_settled_record_passes(self):
        data = records()
        verified_motor(data)
        row = rows(data)["component_drive_motor"]
        self.assertEqual(row["status"], "pass", row["detail"])
        self.assertEqual(
            row["detail"],
            "drive_motor on left_motor and right_motor. Verified on 2026-12-14: GM-12-360, revision B. "
            "Fits with 0.200 mm to spare.",
        )
        self.assertNotIn("A. Reviewer", row["detail"])

    def test_verification_does_not_settle_unknowns_or_estimates(self):
        for name, raw in (("mass", None), ("mass", {"value": 10, "unit": "g", "source": "envelope"})):
            with self.subTest(raw=raw):
                data = records()
                verified_motor(data)["properties"][name] = raw
                self.assertEqual(rows(data)["component_drive_motor"]["status"], "manual")

    def test_parts_without_a_record_stay_open(self):
        data = records()
        data["components"].remove(record(data, "controller"))
        row = rows(data)["components"]
        self.assertEqual(row["status"], "manual")
        self.assertTrue(row["detail"].endswith("No record for controller."))

    def test_without_motion_only_the_envelope_is_compared(self):
        design = plan()
        del design["motion"]
        data = records()
        record(data, "drive_wheel")["properties"]["diameter"]["value"] = 39
        self.assertEqual(rows(data, design)["component_drive_wheel"]["status"], "manual")


class ReplacementWheelTests(unittest.TestCase):
    """Changing a wheel invalidates the geometry, the motion and the commands, in that order."""

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.project = Path(work.name) / "doodle"
        ignore = shutil.ignore_patterns("runs", "releases", "__pycache__")
        shutil.copytree(DOODLE, self.project, ignore=ignore)
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def build(self):
        status = mango.build(self.project)
        report = mango.load(self.project / f"runs/{mango.latest(self.project):03d}/report.json")
        failed = {row["id"] for row in report["checks"] if row["status"] == "fail"}
        return status, failed

    def edit(self, name, change):
        path = self.project / name
        data = json.loads(path.read_text(encoding="utf-8"))
        change(data)
        mango.dump(path, data)
        return data

    def test_a_larger_wheel(self):
        self.assertEqual(self.build(), (0, set()))
        wheel = lambda d: record(d, "drive_wheel")["properties"]["diameter"].update(value=42)  # noqa: E731
        self.edit("components.json", wheel)
        with self.assertRaisesRegex(ValueError, "Design changed"):
            mango.inspect_candidate(self.project)
        self.assertEqual(self.build(), (1, {"component_drive_wheel"}))
        self.edit("plan.json", lambda d: d["parameters"].update(wheel_diameter=42))
        self.assertEqual(self.build(), (1, {"motion_path", "motion_corners"}))  # Old counts, new wheels

        def recount(data):
            counts = list(square.commands(data["parameters"]))
            for command, (_, left, right) in zip(data["motion"]["commands"], counts):
                command["counts"] = {"left_drive": left, "right_drive": right}

        self.edit("plan.json", recount)
        self.assertEqual(self.build(), (0, set()))
        square.check(mango.load(self.project / "plan.json"))  # The plan sends the derived counts
        self.assertEqual(mango.inspect_candidate(self.project).name, "004")


if __name__ == "__main__":
    unittest.main()
