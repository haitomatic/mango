import copy
import json
import tempfile
import unittest
from pathlib import Path

from mango import drive, interfaces, proposal, reference_drive, skill_module, workflow
from mango.doodle_jobs import Doodle
from mango.jobs import Command, Conflict
from test_interfaces import FIXTURE, boxes, record_base

RUN_FILES = frozenset({"assembly.step", "preview.html", "connections.csv", "wiring.svg", "electrical.json",
                       "quantities.csv", "BOM.csv", "source/plan.json", "source/components.json",
                       "source/extras/netlist.json", "report.json"})


def base(board="2130", *, power=False, nets=None, bounds=True):
    """A reviewed Doodle Drive run in memory, generated exactly as a project would be."""
    files = reference_drive.inputs("5133", power, board)
    plan, records = json.loads(files["plan.json"]), json.loads(files["components.json"])
    wiring = json.loads(files["extras/netlist.json"])["nets"]
    return proposal.Base("001", "001-" + "a" * 12, plan, records, nets or wiring,
                         boxes(plan, records) if bounds else None, RUN_FILES)


def slot(**changes):
    data = copy.deepcopy(FIXTURE)
    data["slots"][0].update(changes)
    return interfaces.slots(data)["driver"]


def failing(result):
    return {f["id"] for f in result["findings"] if f["status"] == "fail"}


class ProposalTests(unittest.TestCase):
    def setUp(self):
        self.slot = interfaces.doodle()["driver"]
        self.family = drive.drivers()

    def propose(self, record, start=None, *, within=None, family=None):
        return proposal.propose(start or base(), within or self.slot, record, family or self.family)

    def test_both_boards_rewire_to_the_generated_netlist(self):
        for power in (False, True):
            for before, after in (("2130", "2135"), ("2135", "2130")):
                with self.subTest(power=power, change=f"{before} to {after}"):
                    start = base(before, power=power)
                    result = self.propose(drive.driver(after), start)
                    again = self.propose(drive.driver(after), base(before, power=power))
                    self.assertEqual(json.dumps(result), json.dumps(again))
                    self.assertEqual((result["status"], result["from"], result["to"]), ("ready", before, after))
                    generated = json.loads(reference_drive.inputs("5133", power, after)["extras/netlist.json"])
                    self.assertEqual(list(result["nets"].items()), list(generated["nets"].items()))
                    for net, endpoints in start.nets.items():
                        kept = [e for e in endpoints if not e.startswith("driver.")]
                        self.assertEqual([e for e in result["nets"][net] if not e.startswith("driver.")], kept)
                    self.assertEqual([c["net"] for c in result["changes"]], [
                        "encoder_supply", "left_control_1", "left_control_2", "right_control_1", "right_control_2"])
                    self.assertEqual(result["unchanged"], len(start.nets) - 5)
                    origin = {"2130": [23.0, 14.0], "2135": [24.27, 15.27]}[after]
                    self.assertEqual(result["transform"], {"frame": "deck_top", "rotation_deg": 0, "origin_mm": origin})
                    gpio = [row[2] for row in result["pins"] if row[1].endswith(("control_1", "control_2"))]
                    self.assertEqual(gpio, ["controller.GP2", "controller.GP3", "controller.GP4", "controller.GP5"])
                    self.assertIn("source/extras/netlist.json", result["outputs"])
                    self.assertNotIn("report.json", result["outputs"])
                    self.assertEqual(skill_module("electronics").connections(result["nets"]),
                                     skill_module("electronics").connections(generated["nets"]))
        gap = next(f for f in self.propose(drive.driver("2135"))["findings"] if f["id"] == "separation_controller")
        self.assertEqual((gap["status"], gap["requirement"]), ("pass", "R2"))
        self.assertIn("4.77 mm apart (min 3.5 mm)", gap["detail"])
        same = self.propose(drive.driver("2130"))
        self.assertEqual((same["status"], same["changes"], same["outputs"]), ("ready", [], []))

    def test_each_incompatible_fixture_fails_alone(self):
        oversized = {**drive.driver("2135"), "step_mm": [13, 18, 2.8]}
        nets = copy.deepcopy(base().nets)
        nets["right_control_1"][0] = "controller.GP2"
        no_logic = {k: v for k, v in FIXTURE["slots"][0]["signals"].items() if k != "logic_supply"}
        for record, start, within, expected, reason in (
            (oversized, None, None, "fit", "13 × 18 × 2.8 mm and does not fit slot driver"),
            (drive.driver("2135"), None, slot(signals=no_logic, optional=[]), "rail_logic_supply",
             "VCC and MODE need a logic supply rail, but slot driver provides none"),
            (drive.driver("2135"), base(nets=nets), None, "exclusive_gpio",
             "controller.GP2 is on left_control_1 and right_control_1"),
        ):
            with self.subTest(expected=expected):
                result = self.propose(record, start, within=within)
                self.assertEqual(failing(result), {expected})
                self.assertEqual((result["status"], result["first"]["id"]), ("blocked", expected))
                self.assertIn(reason, result["first"]["detail"])
                self.assertEqual(result["first"]["requirement"], "R2")
                self.assertIsNone(result["alternative"])
        # Without a placement, the boxes cannot be compared. That is unavailable, not a collision.
        result = self.propose(oversized)
        statuses = {f["id"]: f["status"] for f in result["findings"]}
        self.assertEqual(statuses["separation_controller"], "unavailable")
        self.assertIsNone(result["transform"])
        # The 2130 needs no logic rail, so the same project accepts it.
        self.assertEqual(self.propose(drive.driver("2130"), base("2135"), within=slot(
            signals=no_logic, optional=[]))["status"], "ready")

    def test_alternative_only_if_it_passes_the_same_checks(self):
        blocked = {**drive.driver("2135"), "step_mm": [13, 18, 2.8]}
        wide = {**drive.driver("2135"), "number": "9001", "step_mm": [14, 18, 2.8]}
        clone = {**drive.driver("2135"), "number": "9002"}
        family = [drive.driver("2130"), blocked, wide, clone]
        self.assertEqual(self.propose(blocked, family=family)["alternative"], "9002")
        self.assertIsNone(self.propose(blocked, family=family[:3])["alternative"])
        self.assertIsNone(self.propose(clone, family=family)["alternative"])

    def test_measurements_and_ratings(self):
        cases = []
        near = base()
        near.bounds["controller"] = ((-35.5, 13, 28.7), (22, 35, 36.7))
        cases.append((drive.driver("2135"), near, None, "separation_controller", "2.27 mm apart (min 3.5 mm)"))
        cases.append(({**drive.driver("2135"), "supply_v": [7, 12]}, base(power=True), None, "rail_motor_supply",
                      "regulator.VOUT is 5.76–6.24 V. 2135 VIN accepts 7–12 V"))
        cases.append(({**drive.driver("2135"), "logic_v": [4.5, 5.5]}, None, None, "rail_logic_supply",
                      "controller.3V3 is 3.3 V. 2135 VCC and MODE accept 4.5–5.5 V"))
        cases.append((drive.driver("2135"), None, slot(controls=["in_in"]), "control",
                      "2135 uses phase/enable control. Slot driver drives in/in"))
        nets = copy.deepcopy(base().nets)
        nets["return"].remove("controller.GND")
        cases.append((drive.driver("2135"), base(nets=nets), None, "shared_return",
                      "return does not reach controller, which supplies 2135"))
        for record, start, within, expected, reason in cases:
            with self.subTest(expected=expected):
                result = self.propose(record, start, within=within)
                self.assertEqual(failing(result), {expected})
                self.assertIn(reason, result["first"]["detail"])

    def test_missing_evidence_is_unavailable_and_never_blocks(self):
        records = base().records
        for item in records["sources"]:
            if item["id"] == "pico":
                item["kind"] = "estimate"
        estimated = proposal.Base("001", "001-" + "a" * 12, base().plan, records, base().nets, None, RUN_FILES)
        result = self.propose(drive.driver("2135"), estimated)
        statuses = {f["id"]: f["status"] for f in result["findings"]}
        self.assertEqual(result["status"], "ready")
        for key in ("separation_controller", "connector_access", "mounting", "rail_logic_supply"):
            self.assertEqual(statuses[key], "unavailable", key)
        self.assertIn("rebuild measures it", next(f for f in result["findings"]
                                                    if f["id"] == "separation_controller")["detail"])


class BaseRunTests(unittest.TestCase):
    def test_reads_only_the_recorded_run(self):
        from unittest.mock import patch

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        models = {"motor": b"motor", "driver": b"driver"}
        with patch.object(reference_drive, "load_models", return_value=models):
            project = workflow.demo(root / "drive", cad_dir=root)
        candidate = record_base(project)
        loaded = proposal.load(project, candidate)
        self.assertEqual((loaded.run, loaded.candidate), ("001", candidate))
        self.assertEqual(loaded.bounds, boxes(loaded.plan, loaded.records))
        self.assertEqual(loaded.bounds["driver"][0], (23, 14, 28.7))
        self.assertIn("source/extras/netlist.json", loaded.files)
        # The project may change after review. The proposal still reads the run.
        (project / "plan.json").write_text("{}")
        self.assertEqual(proposal.load(project, candidate).plan, loaded.plan)
        for wrong in ("001", "001-" + "0" * 12, "002-" + candidate[4:], None):
            with self.subTest(candidate=wrong), self.assertRaises((ValueError, OSError)):
                proposal.load(project, wrong)
        netlist = project / "runs/001/source/extras/netlist.json"
        netlist.write_bytes(netlist.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "netlist.json differs from run 001"):
            proposal.load(project, candidate)


class MotorPairTests(unittest.TestCase):
    def setUp(self):
        self.family = [drive.catalog(n)["motor"] for n in drive.motor_numbers()]

    def check(self, record, start=None, family=None):
        return proposal.motor_pair(start or base(), record, family or self.family)

    def test_both_pairs_pass_with_their_encoder_scale(self):
        for power in (False, True):
            for number, scale in (("5133", 358.32), ("5135", 617.4)):
                with self.subTest(power=power, motor=number):
                    result = self.check(drive.catalog(number)["motor"], base(power=power))
                    again = self.check(drive.catalog(number)["motor"], base(power=power))
                    self.assertEqual(json.dumps(result), json.dumps(again))
                    self.assertEqual((result["status"], result["from"], result["to"]), ("ready", "5133", number))
                    self.assertEqual(result["scale"], {"before": 358.32, "after": scale})
                    self.assertEqual(result["instances"], ["left_motor", "right_motor"])
                    self.assertEqual(result["changes"], [])
                    self.assertEqual({f["id"]: f["status"] for f in result["findings"]}, {
                        "fit": "pass", "channel_current": "pass", "motor_voltage": "pass", "speed": "pass",
                        "loads": "unavailable"})
                    self.assertEqual(bool(result["outputs"]), number != "5133")
        speed = next(f for f in self.check(drive.catalog("5135")["motor"])["findings"] if f["id"] == "speed")
        self.assertEqual(speed["requirement"], "R4")
        self.assertIn("up to 39.02 rpm on average. 5135 turns at most 420 rpm unloaded", speed["detail"])

    def test_each_incompatible_motor_fails_alone(self):
        motor = drive.catalog("5135")["motor"]
        for changes, expected, reason in (
            ({"stall_a_estimate": 1.6}, "channel_current", "Estimated stall 1.6 A per motor vs 1.2 A per channel"),
            ({"nominal_v": 12}, "motor_voltage", "rated 12 V. The 2130 supplies 2.7–10.8 V"),
            ({"no_load_rpm": 30}, "speed", "up to 39.02 rpm on average. 5135 turns at most 30 rpm"),
        ):
            with self.subTest(expected):
                result = self.check({**motor, **changes})
                self.assertEqual(failing(result), {expected})
                self.assertEqual((result["status"], result["first"]["id"]), ("blocked", expected))
                self.assertIn(reason, result["first"]["detail"])

    def test_unknown_evidence_never_blocks(self):
        motor = drive.catalog("5135")["motor"]
        larger = self.check({**motor, "step_mm": [45, 14.5, 13.6]})
        rerated = self.check({**motor, "nominal_v": 9})
        start = base()
        records = copy.deepcopy(start.records)
        for record in records["components"]:
            if record["id"] == "drive_motor":
                record["properties"].pop("size")
        missing = self.check(motor, proposal.Base(start.run, start.candidate, start.plan, records, start.nets,
                                                  start.bounds, start.files))
        for result, key in ((larger, "fit"), (rerated, "motor_voltage"), (missing, "fit")):
            with self.subTest(key):
                self.assertEqual(result["status"], "ready")
                self.assertEqual(next(f for f in result["findings"] if f["id"] == key)["status"], "unavailable")

    def test_alternative_only_if_it_passes_the_same_checks(self):
        slow = {**drive.catalog("5135")["motor"], "part_number": "9999", "no_load_rpm": 30}
        family = [*self.family, slow]
        self.assertEqual(self.check(slow, family=family)["alternative"], "5135")
        lone = self.check(slow, family=[self.family[0], slow])
        self.assertEqual((lone["status"], lone["alternative"]), ("blocked", None))


class StudioProposalTests(unittest.TestCase):
    def setUp(self):
        import hashlib
        from unittest.mock import patch

        from mango.studio_jobs import managed
        from test_studio_jobs import api

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        cad = root / "cad"
        cad.mkdir()
        for name in ("driver.step", "driver-2135.step"):
            (cad / name).write_bytes(name.encode())

        def fixture(number="5133", *, board="2130"):
            data = drive.catalog(number, board=board)
            content = b"driver" if board == "2130" else b"driver-2135.step"
            data["driver"]["step_sha256"] = hashlib.sha256(content).hexdigest()
            data["motor"]["step_sha256"] = hashlib.sha256(b"motor").hexdigest()
            return data

        self.fixture = fixture
        self.enterContext(patch.object(reference_drive, "catalog", side_effect=fixture))
        self.enterContext(patch.object(reference_drive, "driver", side_effect=lambda n: fixture(board=n)["driver"]))
        self.enterContext(patch.object(reference_drive, "load_models",
                                       return_value={"motor": b"motor", "driver": b"driver"}))
        self.enterContext(patch("mango.drive.vendor_bytes", side_effect=lambda path, part: path.read_bytes()))
        self.trial = self.enterContext(managed(root=root / "studio", cad_dir=cad))
        self.project = self.trial.project
        workflow.write_session(self.project, {**workflow.session(self.project), "phase": "done"})
        self.candidate = record_base(self.project)
        self.call = self.enterContext(api(self.project, self.trial))

    def state(self):
        import sqlite3

        files = {p.relative_to(self.project).as_posix(): p.read_bytes()
                 for p in sorted(self.project.rglob("*")) if p.is_file()}
        with sqlite3.connect(self.trial.workspace / "jobs.db") as db:
            commands = db.execute("SELECT COUNT(*) FROM commands").fetchone()[0]
        return files, commands

    def test_proposal_is_read_only_and_repeatable(self):
        before = self.state()
        self.assertEqual([b["number"] for b in self.call("jobs/session")[1]["drivers"]], ["2130", "2135"])
        status, result = self.call("jobs/proposal/driver/2135")
        self.assertEqual((status, result["status"], result["base"]), (200, "ready", self.candidate))
        self.assertEqual(self.call("jobs/proposal/driver/2135"), (status, result))
        for route in ("jobs/proposal/driver/2136", "jobs/proposal/marker/2135", "jobs/proposal/driver/../2135",
                      "jobs/proposal/motor/2135", "jobs/proposal/motor/5136"):
            self.assertEqual(self.call(route)[0], 404)
        status, motors = self.call("jobs/proposal/motor/5135")
        self.assertEqual((status, motors["status"], motors["base"], motors["to"]),
                         (200, "ready", self.candidate, "5135"))
        self.assertEqual(self.call("jobs/proposal/motor/5135"), (status, motors))
        self.assertEqual(self.state(), before)

    def test_edited_inputs_are_distinct_from_a_stale_tab(self):
        change = {"request": "swap", "driver": "2135", "base": "001-" + "0" * 12}
        self.assertEqual(self.call("jobs", change), (409, {"reason": "stale"}))
        (self.project / "guide.md").write_text("A private edit")
        before = self.state()
        self.assertEqual(self.call("jobs", {**change, "base": self.candidate}), (409, {"reason": "inputs"}))
        self.assertEqual(self.state(), before)

    def test_motor_preview_skips_mesh_decoding_but_still_checks_the_hash(self):
        from unittest.mock import patch

        with patch.object(proposal, "_bounds", side_effect=AssertionError("unexpected mesh decode")):
            result = reference_drive.propose_motor(self.project, self.candidate, "5135")
            self.assertEqual(result["status"], "ready")
            (self.project / "runs/001/preview.html").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "preview.html differs"):
                reference_drive.propose_motor(self.project, self.candidate, "5135")

    def test_rejected_change_leaves_everything_unchanged(self):
        from unittest.mock import patch

        from mango import runner

        oversized = {**self.fixture(board="2135")["driver"], "step_mm": [13, 18, 2.8]}
        before = self.state()
        with patch.object(reference_drive, "driver",
                          side_effect=lambda n: oversized if n == "2135" else self.fixture(board=n)["driver"]):
            status, result = self.call("jobs/proposal/driver/2135")
            self.assertEqual((result["status"], result["first"]["id"], result["alternative"]), ("blocked", "fit", None))
            self.assertEqual(self.call("jobs", {"request": "swap", "driver": "2135", "base": self.candidate}),
                             (409, {"reason": "blocked"}))
        slow = {**self.fixture("5135")["motor"], "no_load_rpm": 30}
        with patch.object(reference_drive, "catalog", side_effect=lambda number="5133", board="2130": {
                **self.fixture(number, board=board), "motor": slow if number == "5135"
                else self.fixture(number, board=board)["motor"]}):
            status, result = self.call("jobs/proposal/motor/5135")
            self.assertEqual((result["status"], result["first"]["id"]), ("blocked", "speed"))
            self.assertEqual(self.call("jobs", {"request": "motors", "motor": "5135", "base": self.candidate})[0], 409)
            with self.assertRaisesRegex(Conflict, "5135 turns at most 30 rpm unloaded"):
                Doodle().validate(self.project, Command("project", "motors", "revise", "5135", self.candidate))
        self.assertEqual(self.state(), before)
        current = runner.snapshot(self.project)
        self.assertEqual((current.candidate, current.status, current.archive), (self.candidate, "review", None))
        self.assertFalse((self.project / "releases").exists())

    def test_failed_rebuild_stays_inspectable(self):
        import time

        status, data = self.call("jobs", {"request": "swap", "driver": "2135", "base": self.candidate})
        self.assertEqual(status, 202)
        for _ in range(600):
            event = self.call("jobs/" + data["job"])[1]
            if event["state"] in ("completed", "failed", "interrupted"):
                break
            time.sleep(0.1)
        # The placeholder vendor models cannot be imported, so the rebuild fails after regeneration.
        self.assertEqual(event["state"], "failed")
        attempts = self.call("attempts")[1]
        self.assertEqual([a["id"] for a in attempts], ["002"])
        status, failed = self.call("002/summary")
        self.assertEqual((status, failed["decision"]["state"]), (200, "failed"))
        self.assertEqual(json.loads((self.project / "plan.json").read_text())["parameters"]["driver_x"], 24.27)
        status, reviewed = self.call("latest/summary")
        self.assertEqual((status, reviewed["candidate"]), (200, self.candidate))
