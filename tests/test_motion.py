"""M2.1: the motion section of a plan. Validation only. test_mango compares it with real solids."""

import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / ".agents/skills/mango/scripts"))
sys.path.append(str(ROOT / "examples/doodle/extras"))

import plan as schema
import square


def doodle():
    return json.loads((ROOT / "examples/doodle/plan.json").read_text(encoding="utf-8"))


def motion_of(plan):
    schema.validate(plan)
    return schema.motion(plan)


class ExpressionTests(unittest.TestCase):
    params = {"track": 92, "wheel_diameter": 40, "half-track": 46}

    def test_values(self):
        for text, value in [
            (7, 7.0),
            (-2.5, -2.5),
            ("-$track / 2", -46.0),
            ("$wheel_diameter/2", 20.0),
            ("($track + 8) * 2", 200.0),
            ("-(-3)", 3.0),
            ("1e2 / 4", 25.0),
            ("$half-track * 2", 92.0),  # Names may contain hyphens, so put spaces around minus
            ("$track - 2", 90.0),
        ]:
            with self.subTest(text=text):
                self.assertEqual(schema.quantity(text, self.params, "x"), value)

    def test_rejections(self):
        for text, message in [
            ("$nope", "unknown parameter nope"),
            ("$track-2", "unknown parameter track-2"),
            ("2 +", "ends too early"),
            ("(1 + 2", "unclosed parenthesis"),
            ("1 / 0", "divides by zero"),
            ("2 ^ 3", "cannot read"),
            ("abs(2)", "cannot read"),
            ("$track $track", "extra text"),
            ("* 3", "unexpected"),
            ("1e308 * 10", "not finite"),
            ("", "needs a number"),
            (True, "needs a number"),
            (None, "needs a number"),
            (float("inf"), "needs a number"),
        ]:
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, message):
                schema.quantity(text, self.params, "x")


class MotionContractTests(unittest.TestCase):
    def test_doodle_motion_resolves_from_the_parameters(self):
        spec = motion_of(doodle())
        self.assertEqual(spec["forward"], (0.0, 1.0, 0.0))
        self.assertEqual(spec["joints"]["left_axle"]["origin"], (-46.0, 0.0, 20.0))
        self.assertEqual(spec["joints"]["right_axle"]["origin"], (46.0, 0.0, 20.0))
        drive = {"left": "left_axle", "right": "right_axle", "wheel_diameter": 40.0, "track": 92.0}
        self.assertEqual(spec["drive"], drive)
        self.assertEqual(spec["actuators"]["left_drive"]["counts_per_rev"], 360.0)
        self.assertEqual(spec["contacts"], {"glide": {"part": "skid", "at": (0.0, -31.0, 0.0)}})
        self.assertEqual(spec["tool"], {"part": "marker", "at": (0.0, 0.0, 0.0)})
        self.assertEqual(spec["target"]["path"][2], (-50.0, 50.0))

    def test_dimensions_live_in_one_place(self):
        # Changing a parameter moves the joints and the drive together, so they stay consistent.
        plan = doodle()
        plan["parameters"].update(track=100, wheel_diameter=50)
        spec = motion_of(plan)
        self.assertEqual(spec["joints"]["left_axle"]["origin"], (-50.0, 0.0, 25.0))
        self.assertEqual((spec["drive"]["track"], spec["drive"]["wheel_diameter"]), (100.0, 50.0))

    def test_commands_are_the_square_replay(self):
        # The plan's commands are the counts extras/square.py derives, one second per stroke.
        plan = doodle()
        spec = motion_of(plan)
        expected = list(square.commands(plan["parameters"]))
        got = [(c["note"], c["counts"]["left_drive"], c["counts"]["right_drive"]) for c in spec["commands"]]
        self.assertEqual(got, expected)
        self.assertEqual([c["start"] for c in spec["commands"]], [float(i) for i in range(8)])

    def test_target_is_independent_of_the_commands(self):
        # The target comes from the prompt. Changing the command parameters must not move it.
        plan = doodle()
        plan["parameters"]["side_length"] = 60
        self.assertEqual(motion_of(plan)["target"]["path"][1], (0.0, 50.0))

    def test_format(self):
        plan = doodle()
        for version in (1, None):
            with self.subTest(version=version):
                old = copy.deepcopy(plan)
                if version is None:
                    del old["format_version"]
                else:
                    old["format_version"] = version
                with self.assertRaisesRegex(ValueError, "motion needs format_version 2"):
                    schema.validate(old)
        without = {k: v for k, v in plan.items() if k != "motion"}
        schema.validate({**without, "format_version": 1})  # Format 1 plans stay valid
        self.assertIsNone(schema.motion(without))
        # motion_* check IDs are reserved only when the plan generates them.
        named = copy.deepcopy(without)
        named["checks"][0]["id"] = "motion_width"
        schema.validate(named)
        named["motion"] = plan["motion"]
        with self.assertRaisesRegex(ValueError, "Reserved check ID motion_width"):
            schema.validate(named)
        # Obstacles arrived in format 3. Mango 0.3.0 reads format 2 and would skip them silently.
        walled = copy.deepcopy(plan)
        walled["motion"]["obstacles"] = [
            {"id": "wall", "requirement": "R4", "box": {"min": [0, 60, 0], "max": [10, 70, 10]}}
        ]
        self.assertEqual(motion_of(walled)["obstacles"]["wall"]["box"], ((0, 60, 0), (10, 70, 10)))
        walled["format_version"] = 2
        with self.assertRaisesRegex(ValueError, "motion.obstacles needs format_version 3"):
            schema.validate(walled)

    def test_rejections(self):
        def joint(i, **values):
            return lambda m: m["joints"][i].update(values)

        def obstacle(**values):
            item = {"id": "wall", "requirement": "R4", "box": {"min": [0, 60, 0], "max": [10, 70, 10]}}
            item.update(values)
            return lambda m: m.update(obstacles=[{k: v for k, v in item.items() if v is not None}])

        def without_commands(m):
            obstacle()(m)
            del m["commands"], m["target"]

        cylinder = {"at": [0, 60], "radius": 5, "height": 10}
        cases = [
            ("not an object", lambda m: m.clear() or m.update(frame=[]), "motion.frame"),
            ("misspelt section", lambda m: m.update(obstacle=[]), "motion has unknown fields obstacle"),
            ("forward up", lambda m: m["frame"].update(forward="+z"), "motion.frame needs forward"),
            ("no origin text", lambda m: m["frame"].pop("origin"), "motion.frame needs forward"),
            ("no joints", lambda m: m.update(joints=[]), "nonempty list of joints"),
            ("joint type", joint(0, type="prismatic"), "type revolute or fixed"),
            ("same parts", joint(0, parent="left_wheel"), "two different part IDs"),
            ("unknown part", joint(0, child="tyre"), "two different part IDs"),
            ("two parents", joint(1, child="left_wheel"), "child of both left_axle and right_axle"),
            ("zero axis", joint(0, axis=[0, 0, 0]), "nonzero direction"),
            ("short origin", joint(0, origin=[0, 0]), "origin needs 3 numbers"),
            ("limits miss zero", joint(0, limits_deg=[10, 90]), "span the zero pose"),
            ("fixed with axis", joint(0, type="fixed"), "takes no origin, axis or limits"),
            (
                "loop",
                lambda m: m["joints"].append(
                    {"id": "back", "type": "fixed", "parent": "left_wheel", "child": "left_motor"}
                ),
                "loop",
            ),
            ("actuator joint", lambda m: m["actuators"][0].update(joint="nowhere"), "needs a revolute joint"),
            ("two actuators", lambda m: m["actuators"][1].update(joint="left_axle"), "than one actuator"),
            ("direction", lambda m: m["actuators"][0].update(direction=0), "direction 1 or -1"),
            ("resolution", lambda m: m["actuators"][0].update(counts_per_rev=0), "positive counts_per_rev"),
            ("drive kind", lambda m: m["drive"].update(kind="ackermann"), "differential"),
            ("same wheel", lambda m: m["drive"].update(right="left_axle"), "different joints"),
            ("unactuated", lambda m: m["actuators"].pop(), "needs an actuator"),
            ("limited wheel", joint(0, limits_deg=[-90, 90]), "without limits"),
            ("not parallel", joint(1, axis=[1, 0.1, 0]), "parallel axes"),
            ("tilted axle", lambda m: [j.update(axis=[1, 0, 0.1]) for j in m["joints"]], "horizontal"),
            ("along forward", lambda m: m["frame"].update(forward="+x"), "across the forward"),
            ("off the axle line", joint(1, origin=["$track / 2", 5, "$wheel_diameter / 2"]), "one axle line"),
            ("track", lambda m: m["drive"].update(track=90), "drive.track apart"),
            ("wheel height", lambda m: m["drive"].update(wheel_diameter=44), "wheel_diameter / 2"),
            ("swapped", lambda m: m["drive"].update(left="right_axle", right="left_axle"), "on the left"),
            ("contact height", lambda m: m["contacts"][0].update(at=[0, -31, 1]), "on the ground"),
            ("contact part", lambda m: m["contacts"][0].update(part="caster"), "Contact glide needs a part"),
            ("tool part", lambda m: m["tool"].update(part="pen"), "tool needs a part"),
            ("overlap", lambda m: m["commands"][1].update(start_s=0.5), "before the previous command ends"),
            ("duration", lambda m: m["commands"][0].update(duration_s=0), "positive duration_s"),
            ("actuator name", lambda m: m["commands"][0]["counts"].update(wheel=3), "unknown actuator wheel"),
            ("fraction", lambda m: m["commands"][0]["counts"].update(left_drive=1.5), "whole number"),
            ("no counts", lambda m: m["commands"][0].update(counts={}), "at least one actuator"),
            ("no commands", lambda m: m.update(commands=[]), "at least one command"),
            ("requirement", lambda m: m["target"].update(requirement="R9"), "requirement ID"),
            ("no tool", lambda m: m.pop("tool"), "needs a tool to trace"),
            ("one point", lambda m: m["target"].update(path=[[0, 0]]), "at least two points"),
            ("3D point", lambda m: m["target"]["path"].append([0, 0, 0]), r"path\[5\] needs 2 numbers"),
            ("tolerance", lambda m: m["target"].update(tolerance=0), "positive tolerance"),
            ("obstacle field", obstacle(height=3), "Obstacle wall has unknown fields height"),
            ("obstacle requirement", obstacle(requirement="R9"), "Obstacle wall needs a requirement ID"),
            ("negative clearance", obstacle(clearance=-1), "clearance of 0 mm or more"),
            ("two shapes", obstacle(cylinder=cylinder), "either a box or a cylinder"),
            ("no shape", obstacle(box=None), "either a box or a cylinder"),
            ("box corners", obstacle(box={"min": [0, 60, 0]}), "box needs min and max"),
            ("inverted box", obstacle(box={"min": [10, 60, 0], "max": [0, 70, 10]}), "min below max"),
            ("below ground", obstacle(box={"min": [0, 60, -1], "max": [10, 70, 10]}), "at Z = 0 or higher"),
            ("cylinder fields", obstacle(box=None, cylinder={"at": [0, 60], "radius": 5}), "at, radius and"),
            ("flat cylinder", obstacle(box=None, cylinder={**cylinder, "height": 0}), "positive radius"),
            ("nothing to replay", without_commands, "obstacles needs commands to replay"),
        ]
        for name, change, message in cases:
            with self.subTest(name):
                plan = doodle()
                change(plan["motion"])
                with self.assertRaisesRegex(ValueError, message):
                    schema.validate(plan)

    def test_a_repair_cannot_move_the_target(self):
        from mango import workflow

        plan = doodle()
        frozen = workflow.criteria(plan)
        self.assertEqual(frozen["motion_target"], plan["motion"]["target"])
        self.assertEqual(json.loads(json.dumps(frozen)), frozen)  # Survives the session file
        moved = copy.deepcopy(plan)
        moved["motion"]["target"]["tolerance"] = 5
        self.assertNotEqual(workflow.criteria(moved), frozen)
        # Commands and joints may change in a repair. Only the target is an acceptance criterion.
        moved = copy.deepcopy(plan)
        moved["motion"]["commands"][0]["counts"]["left_drive"] = 150
        self.assertEqual(workflow.criteria(moved), frozen)
        # Obstacles are frozen too, so a repair cannot clear the way by moving them.
        walled = copy.deepcopy(plan)
        walled["motion"]["obstacles"] = [
            {"id": "wall", "requirement": "R4", "box": {"min": [0, 60, 0], "max": [10, 70, 10]}}
        ]
        frozen = workflow.criteria(walled)
        self.assertEqual(frozen["motion_obstacles"], walled["motion"]["obstacles"])
        for change in (lambda o: o.clear(), lambda o: o[0]["box"]["min"].__setitem__(0, 20)):
            moved = copy.deepcopy(walled)
            change(moved["motion"]["obstacles"])
            self.assertNotEqual(workflow.criteria(moved), frozen)
        # Plans without a target keep the criteria keys Mango 0.2.0 saved in sessions.
        del plan["motion"]
        keys = {"requirements", "checks", "build_volume_mm", "printed"}
        self.assertEqual(set(workflow.criteria(plan)), keys)

    def test_optional_pieces(self):
        # A hinged flag: one limited revolute joint, no drive, contacts, tool, commands or target.
        plan = doodle()
        plan["motion"] = {
            "frame": {"forward": "+y", "origin": "Marker tip"},
            "joints": [
                {
                    "id": "flag_hinge",
                    "type": "revolute",
                    "parent": "deck",
                    "child": "controller",
                    "origin": [0, 24, 25],
                    "axis": [0, 0, 1],
                    "limits_deg": [-90, 90],
                },
                {"id": "pen_clip", "type": "fixed", "parent": "controller", "child": "marker"},
            ],
        }
        spec = motion_of(plan)
        self.assertEqual(spec["joints"]["flag_hinge"]["limits"], (-90.0, 90.0))
        clip = {"type": "fixed", "parent": "controller", "child": "marker"}
        self.assertEqual(spec["joints"]["pen_clip"], clip)
        self.assertIsNone(spec["drive"])
        rest = (spec["contacts"], spec["commands"], spec["tool"], spec["target"])
        self.assertEqual(rest, ({}, [], None, None))


if __name__ == "__main__":
    unittest.main()
