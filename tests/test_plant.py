"""Motor model: physics against closed-form results, the shape check, and the closed loop on
the Doodle drive.

The plant is an estimate from published motor ratings. These tests check that it reproduces those
ratings and obeys its own stated physics; nothing here measures a real motor.
"""

import copy
import hashlib
import io
import json
import math
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from test_control import derive, doodle, fake_project

from mango import cli, control, plant, reference_drive

# balance.json of the 5133 / 2130 Power build (CAD-measured mass; inertia estimated with bounds).
BALANCE = {"total_g": 150.0, "inertia_kg_m2": 1.7249598466399714e-04,
           "inertia_bounds_kg_m2": [7.751156631601197e-05, 4.5665029642370515e-04], "missing": []}
LOAD = {"rolling_coefficient": 0.03}
KGF_CM = 0.0980665  # N m


def doodle_plant(motor="5133", board="2130", load=LOAD):
    """The Doodle Power build's contract, records and motor model, from fixture balance values."""
    plan, records, netlist = doodle(motor, True, board)
    contract = derive(plan, records, netlist)
    return contract, records, plant.derive(contract, plan, records, BALANCE, load)


def frictionless(mm=(0.1, 0.1), track=100.0):
    """A model with no friction or drive, to check the pose integration on its own."""
    return plant.Model(("L", "R"), (0.0, 0.0), (0.0, 0.0), (0.0, 0.0), ((1e-6, 0.0), (0.0, 1e-6)), mm, track,
                       (0.0, 0.0), (0.0, 0.0, 0.0), 0)


def drive_for(world, drive, seconds, steps=10, active=(True, True), held=(False, False)):
    for _ in range(round(seconds / 0.01)):
        for _ in world.advance(drive, list(active), list(held), 0.01, steps):
            pass


class RecordTests(unittest.TestCase):
    def test_power_build_resolves_from_its_records(self):
        contract, _, model = doodle_plant()
        self.assertEqual(model["status"], "resolved")
        left, right = model["actuators"]
        self.assertEqual((left["side"], right["side"]), ("left", "right"))
        self.assertEqual((left["rated_v"], left["no_load_rpm"], left["stall_a"], left["no_load_a"]),
                         (6, 720, 0.67, 0.07))
        self.assertAlmostEqual(left["stall_nm"], 0.33 * KGF_CM, places=12)
        self.assertEqual(model["supply_v"], contract["supply"]["motor_v"])
        self.assertEqual(model["body"], {"mass_kg": 0.15, "yaw_inertia_kg_m2": BALANCE["inertia_kg_m2"],
                                         "yaw_inertia_range_kg_m2": BALANCE["inertia_bounds_kg_m2"],
                                         "rolling_coefficient": 0.03})
        # A positive count rolls each wheel forward by pi d / counts_per_rev.
        diameter = model["drive"]["wheel_diameter_mm"]
        for a in model["actuators"]:
            self.assertAlmostEqual(abs(a["mm_per_count"]), math.pi * diameter / a["counts_per_rev"], places=9)
        self.assertEqual(plant.dumps(model), plant.dumps(copy.deepcopy(model)))

    def test_missing_inputs_leave_it_unresolved_with_a_reason(self):
        plan, records, netlist = doodle("5133", False, "2130")
        contract = derive(plan, records, netlist)
        self.assertIn("no recorded voltage", plant.derive(contract, plan, records, BALANCE, LOAD)["reason"])
        plan, records, netlist = doodle()
        contract = derive(plan, records, netlist)
        partial = {**BALANCE, "missing": ["battery"]}
        self.assertIn("no complete mass", plant.derive(contract, plan, records, partial, LOAD)["reason"])
        self.assertIn("no complete mass", plant.derive(contract, plan, records, None, LOAD)["reason"])
        motor = next(c for c in records["components"] if c["id"] == "drive_motor")
        motor["properties"].pop("stall_torque")
        found = plant.derive(contract, plan, records, BALANCE, LOAD)
        self.assertEqual(found["status"], "unresolved")
        self.assertIn("published stall torque", found["reason"])
        report, traces = plant.study(contract, found)
        self.assertEqual((report["status"], traces), ("skipped", {}))

    def test_without_rolling_resistance_it_says_so(self):
        _, _, model = doodle_plant(load=None)
        self.assertEqual(model["body"]["rolling_coefficient"], 0.0)
        self.assertTrue(any("No rolling resistance" in a for a in model["assumptions"]))

    def test_from_run_checks_the_run_manifest(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        files = reference_drive.inputs("5133", True, "2130")
        project, candidate = fake_project(root, files, run_files={"balance.json": json.dumps(BALANCE)})
        contract = control.from_run(project, candidate)
        model = plant.from_run(project, candidate, contract)
        self.assertEqual(model["status"], "resolved")
        self.assertEqual(model["body"]["mass_kg"], 0.15)
        self.assertEqual(sorted(model["source"]["files"]), ["balance.json", "source/extras/motion-load.json"])
        (project / "runs/001/balance.json").write_text(json.dumps({**BALANCE, "total_g": 15}))
        with self.assertRaisesRegex(plant.PlantError, "balance.json differs from run 001"):
            plant.from_run(project, candidate, contract)


class PhysicsTests(unittest.TestCase):
    def setUp(self):
        contract, _, record = doodle_plant(load=None)  # No rolling resistance: the motor alone
        self.record = record
        self.model = plant.model(record)

    def test_reproduces_the_published_ratings(self):
        m, a = self.model, self.record["actuators"][0]
        radians = 2 * math.pi / a["counts_per_rev"]
        # Stalled at full duty, the shaft delivers the published stall torque.
        self.assertAlmostEqual((m.drive[0] * 1000 - m.friction[0]) / radians, a["stall_nm"], places=12)
        # At full duty and no load, both wheels settle at the published no-load speed.
        world = plant.World(m)
        drive_for(world, (1000, 1000), 2.0)
        top = a["no_load_rpm"] / 60 * a["counts_per_rev"]
        for speed in world.speed:
            self.assertAlmostEqual(abs(speed) / top, 1.0, places=6)

    def test_stiction_threshold_is_the_no_load_current_share(self):
        # Friction holds a wheel until the duty passes 1000 x 0.07 / 0.67 = 104.48 permille at rated voltage.
        k = 0.07 / 0.67
        self.assertAlmostEqual(self.model.friction[0] / self.model.drive[0], 1000 * k, places=9)
        for duty, moves in ((104, False), (105, True)):
            world = plant.World(self.model)
            sign = [1 if mm > 0 else -1 for mm in self.model.mm]  # Forward on both wheels
            drive_for(world, (duty * sign[0], duty * sign[1]), 0.05)
            self.assertEqual(any(world.speed), moves, duty)
        contract = derive(*doodle())
        self.assertEqual([a["start_permille"] for a in contract["actuators"]], [104, 104])

    def test_mass_matrix_gives_the_robot_mass_and_yaw_inertia(self):
        m, body = self.model, self.record["body"]
        c = [mm / 1000 for mm in m.mm]
        track = self.record["drive"]["track_mm"] / 1000

        def energy(ground):
            q = [g / ci for g, ci in zip(ground, c)]
            return sum(q[i] * m.mass[i][j] * q[j] for i in range(2) for j in range(2)) / 2

        left = m.left
        straight, pivot = [1.0, 1.0], [0.0, 0.0]
        pivot[left], pivot[1 - left] = -1.0, 1.0
        self.assertAlmostEqual(energy(straight), body["mass_kg"] / 2, places=12)
        self.assertAlmostEqual(energy(pivot), body["yaw_inertia_kg_m2"] * (2 / track) ** 2 / 2, places=12)

    def test_coasting_stops_on_friction_alone_without_reversing(self):
        # Rolling straight at u, friction F per wheel decelerates the robot at 2 F / m: it stops at
        # t = u m / 2 F and stays stopped.
        m, u = self.model, 0.2  # m/s
        world = plant.World(m)
        world.speed = [u / (mm / 1000) for mm in m.mm]
        force = m.friction[0] / (abs(m.mm[0]) / 1000)  # N at the ground
        stop = u * self.record["body"]["mass_kg"] / (2 * force)
        speeds, h = [], 0.001
        for _ in range(round(2 * stop / h)):
            for _ in world.advance((0, 0), [False, False], [False, False], h, 1):
                pass
            speeds.append(world.speed[0] * (1 if m.mm[0] > 0 else -1))
        stopped = next(i for i, v in enumerate(speeds) if v == 0)
        self.assertLessEqual(abs((stopped + 1) * h - stop), h)
        self.assertTrue(all(v >= 0 for v in speeds) and not any(speeds[stopped:]))

    def test_blocked_wheel_holds_while_the_other_turns(self):
        world = plant.World(self.model)
        drive_for(world, (500, 500), 0.2, held=(True, False))
        self.assertEqual(world.speed[0], 0.0)
        self.assertEqual(world.position[0], 0.0)
        self.assertNotEqual(world.speed[1], 0.0)

    def test_pose_follows_the_exact_arc(self):
        # Wheels at 10 and 30 mm/s on a 100 mm track: radius 100 mm, 0.2 rad/s, about the left side.
        for steps in (1, 7, 100):
            world = plant.World(frictionless())
            world.speed = [100.0, 300.0]
            for _ in world.advance((0, 0), [False, False], [False, False], 1.0, steps):
                pass
            x, y, yaw = world.pose
            self.assertAlmostEqual(yaw, 0.2, places=12)
            self.assertAlmostEqual(x, 100 * math.sin(0.2), places=9)
            self.assertAlmostEqual(y, 100 * (1 - math.cos(0.2)), places=9)
        world = plant.World(frictionless())
        world.speed = [-100.0, 100.0]
        for _ in world.advance((0, 0), [False, False], [False, False], 1.0, 3):
            pass
        self.assertAlmostEqual(world.pose[0], 0.0, places=12)
        self.assertAlmostEqual(world.pose[2], 0.2, places=12)

    def test_encoder_reports_the_nearest_count(self):
        self.assertEqual([plant.reading(p) for p in (0.49, 0.5, 2.5, -0.5, -0.51, -2.6)], [0, 1, 3, 0, -1, -3])


class ShapeTests(unittest.TestCase):
    LINE = {"tolerance_mm": 1, "path": [[0, 0], [50, 0]]}

    @staticmethod
    def path(points):
        return [(i * 0.01, x, y) for i, (x, y) in enumerate(points)]

    def test_a_60_mm_stroke_fails_a_50_mm_target(self):
        exact = self.path([(x / 10, 0) for x in range(501)])
        self.assertTrue(plant.shape(self.LINE, exact)["passed"])
        long = self.path([(x / 10, 0) for x in range(601)])
        result = plant.shape(self.LINE, long)
        self.assertFalse(result["passed"])
        self.assertAlmostEqual(result["end_mm"], 10.0)

    def test_sampling_slack_counts_against_the_tolerance(self):
        fine = plant.shape(self.LINE, self.path([(x / 10, 0.8) for x in range(501)]))
        self.assertTrue(fine["passed"])
        self.assertAlmostEqual(fine["slack_mm"], 0.05)
        coarse = plant.shape(self.LINE, self.path([(x, 0.8) for x in range(51)]))
        self.assertFalse(coarse["passed"])  # 0.8 + 0.5 > 1: a miss could hide between samples
        self.assertAlmostEqual(coarse["worst_mm"], 0.8)

    def test_corners_must_be_reached_in_order(self):
        square = {"tolerance_mm": 1, "path": [[0, 0], [10, 0], [10, 10]]}
        along = [(x / 10, 0) for x in range(101)] + [(10, y / 10) for y in range(1, 101)]
        self.assertTrue(plant.shape(square, self.path(along))["passed"])
        cut = plant.shape(square, self.path([(t / 10, t / 10) for t in range(101)]))
        self.assertFalse(cut["passed"])
        self.assertFalse(cut["corners"][1]["reached"])
        backwards = plant.shape(square, self.path(list(reversed(along))))
        self.assertEqual(backwards["worst_mm"], 0.0)
        self.assertFalse(backwards["passed"])


class ClosedLoopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.studies = {}
        for motor, board in (("5133", "2130"), ("5135", "2135")):
            contract, _, model = doodle_plant(motor, board)
            cls.studies[motor] = (contract, model, *plant.study(contract, model))

    def test_doodle_passes_every_case_at_both_step_sizes(self):
        for motor, (contract, model, report, traces) in self.studies.items():
            with self.subTest(motor=motor):
                self.assertEqual(report["result"], "pass", json.dumps(report["cases"], indent=1)[:3000])
                cases = {c["name"]: c for c in report["cases"]}
                self.assertEqual(list(cases), ["nominal", "heavy", "drag", "reversed", "blocked", "missed"])
                tolerance = model["target"]["tolerance_mm"]
                for name in ("nominal", "heavy", "drag"):
                    self.assertEqual(cases[name]["final_state"], "done")
                    self.assertLessEqual(cases[name]["shape"]["worst_mm"] + cases[name]["shape"]["slack_mm"],
                                         tolerance)
                # A reversed encoder makes the error grow as the wheel turns: the tracking limit names it.
                self.assertEqual(cases["reversed"]["fault"], "tracking:left_drive")
                self.assertTrue(cases["blocked"]["fault"].endswith(":left_drive"))
                config = control.load(contract)
                for name in ("reversed", "blocked"):
                    self.assertLessEqual(cases[name]["detected_after_ms"], config.timeout * config.tick_us / 1000)
                    self.assertEqual(cases[name]["half_step"]["fault"], cases[name]["fault"])
                self.assertEqual(cases["missed"]["final_state"], "done")
                self.assertFalse(cases["missed"]["shape"]["passed"])
                self.assertGreater(cases["missed"]["shape"]["end_mm"], tolerance)
                for case in report["cases"]:
                    self.assertEqual(hashlib.sha256(traces[case["trace"]].encode()).hexdigest(), case["trace_sha256"])

    def test_direct_case_replay_matches_the_study_including_inertia(self):
        contract, model, _, traces = self.studies["5133"]
        config = control.load(contract)
        heavy = next(case for case in plant.cases(config, model) if case.name == "heavy")
        direct = plant.run(config, model, heavy)
        self.assertEqual(direct.trace, traces["traces/plant-heavy.csv"])
        self.assertEqual(direct.world, traces["traces/plant-heavy-world.csv"])
        self.assertNotEqual(direct.world, traces["traces/plant-nominal-world.csv"])

    def test_studies_are_deterministic(self):
        contract, model, report, traces = self.studies["5133"]
        again, retraced = plant.study(copy.deepcopy(contract), copy.deepcopy(model))
        self.assertEqual((again, retraced), (report, traces))

    def test_the_old_controller_stalls_on_the_motor_model(self):
        # The format 1 rules ( no friction compensation, boost or rest) stop short: the last
        # counts of a move need less duty than friction allows, and the wheel never gets there.
        contract, model, _, _ = self.studies["5133"]
        old = copy.deepcopy(contract)
        old["format_version"] = 1
        for actuator in old["actuators"]:
            actuator.pop("start_permille")
        for key in ("tracking_limit_counts", "stall_boost_permille", "rest_between_moves"):
            old["policy"].pop(key)
        report, _ = plant.study(old, model)
        nominal = report["cases"][0]
        self.assertEqual(nominal["final_state"], "fault")
        self.assertTrue(nominal["fault"].startswith(("feedback_lost:", "timeout:")), nominal["fault"])

    def test_more_friction_than_the_policy_handles_fails_safely(self):
        # Three times the motor's own friction is beyond the tuned range: the run must stop with a
        # fault, never finish quietly off the path.
        contract, model, _, _ = self.studies["5133"]
        config = control.load(contract)
        case = plant.Case("rough", "", plant.cases(config, model)[0].ticks, {1: ("start",)}, "draw", drag=3.0)
        result = plant.run(config, model, case)
        self.assertEqual(result.modes[-1], "fault")
        self.assertTrue(all(v == 0 for v in result.speeds))

    def test_summary_lines_are_plain(self):
        contract, model, report, _ = self.studies["5133"]
        text = "\n".join(plant.lines(model, report))
        self.assertIn("On the motor model  ·  150 g robot, 6 V", text)
        self.assertIn("pass  Runs the plan and traces the target", text)
        self.assertIn("A reversed encoder stops the robot: caught after", text)
        self.assertIn("The shape check catches 3 mm of travel the encoders missed", text)


class CommandTests(unittest.TestCase):
    def test_control_command_runs_the_closed_loop(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        project, candidate = fake_project(root, reference_drive.inputs("5133", True, "2130"),
                                          run_files={"balance.json": json.dumps(BALANCE)})
        out = root / "out"
        shown = io.StringIO()
        with redirect_stdout(shown):
            code = cli.main(["--plain", "control", str(project), "--out", str(out)])
        self.assertEqual(code, 0, shown.getvalue())
        self.assertIn("On the motor model", shown.getvalue())
        report = json.loads((out / "controller-report.json").read_text())
        loop = report["closed_loop"]
        self.assertEqual((loop["status"], loop["result"]), ("run", "pass"))
        self.assertEqual(loop["plant_sha256"], hashlib.sha256((out / "plant.json").read_bytes()).hexdigest())
        for case in loop["cases"]:
            self.assertTrue((out / case["trace"]).is_file())
            self.assertTrue((out / case["world"]).is_file())


if __name__ == "__main__":
    unittest.main()
