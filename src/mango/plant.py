"""Closed loop: the controller drives a modelled robot, and the robot's encoders answer.

The scenario replay uses an ideal plant that reaches every setpoint by the next tick. Here a separate
plant keeps moving under drive. The controller samples the encoders at the start of each tick,
and its drive holds until the next one. Nothing reads a clock or a device, so a case always gives
the same trace.

The motor and contact equations live in dynamics.py. Replay I/O is shared with the ideal model.
Encoders report the nearest whole count of the true shaft position. The drawn-shape check uses
the plan's target and tolerance and the robot pose integrated from the true wheel travel. It never
reads the controller's state.
"""

import csv
import io
import math
from dataclasses import dataclass

from . import replay_io, skill_module
from .dynamics import GRAVITY, Model, PlantError, World, friction_step, model, reading
from .replay_io import world_columns
from .virtual_controller import Sample, initial, step

# Preserve the public plant API for existing callers and third-party studies.
__all__ = [
    "DRAG", "FORMAT", "GRAVITY", "HEAVY", "LOST_TOLERANCES", "SUBSTEPS", "TORQUE_UNITS", "UP",
    "Case", "Model", "PlantError", "Result", "World", "cases", "derive", "dumps", "evaluate",
    "friction_step", "from_run", "lines", "model", "path_error", "reading", "run", "shape",
    "study", "world_columns",
]

FORMAT = 1
SUBSTEPS = 10  # Plant integration steps per controller tick
TORQUE_UNITS = {"kgf cm": 0.0980665, "N m": 1.0, "N mm": 0.001, "mN m": 0.001}
UP = (0.0, 0.0, 1.0)


# ---- Plant record ----------------------------------------------------------------------------------


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _scalar(record, name):
    value = ((record or {}).get("properties") or {}).get(name)
    if not value or value.get("value") is None:
        return None, None
    return value["value"], value.get("unit")


def derive(contract, plan, records, balance, load=None):
    """The plant record for one candidate, or an unresolved record that says what is missing. Pure."""
    def unresolved(reason):
        return {"format_version": FORMAT, "status": "unresolved", "reason": reason}

    motion = skill_module("plan").motion(plan) or {}
    drive = motion.get("drive")
    if not drive:
        return unresolved("The motor model covers two-wheel differential drives so far.")
    supply = contract["supply"]["motor_v"]
    if supply is None:
        return unresolved("The motor supply has no recorded voltage, so the motor model cannot set its speed.")
    if not isinstance(balance, dict) or balance.get("missing") != [] or not balance.get("total_g") \
            or not balance.get("inertia_kg_m2"):
        return unresolved("The robot has no complete mass and inertia estimate, so the motor model has no load.")
    by_joint = {spec["joint"]: key for key, spec in motion["actuators"].items()}
    sides = {"left": by_joint.get(drive["left"]), "right": by_joint.get(drive["right"])}
    ids = [a["id"] for a in contract["actuators"]]
    if sorted(ids) != sorted(sides.values()):
        return unresolved("The motor model covers designs whose only motors are the two drive wheels.")
    tool = motion.get("tool")
    parents = {joint["child"]: joint for joint in motion["joints"].values()}
    part = tool["part"] if tool else None
    while part in parents:
        if parents[part]["type"] == "revolute":
            return unresolved("The traced tool moves on a joint, which the motor model does not cover yet.")
        part = parents[part]["parent"]

    owners = {p: r for r in (records or {}).get("components", []) for p in r.get("parts", [])}
    forward = motion["forward"]
    left, right = (motion["joints"][drive[side]]["origin"] for side in ("left", "right"))
    centre = ((left[0] + right[0]) / 2, (left[1] + right[1]) / 2)
    actuators = []
    for item in contract["actuators"]:
        spec = motion["actuators"][item["id"]]
        record = owners.get(item["part"])
        values = {}
        for name in ("stall_torque", "stall_current", "no_load_current", "no_load_speed", "voltage"):
            values[name] = _scalar(record, name)
        missing = [name.replace("_", " ") for name, (v, _) in values.items() if v is None]
        if missing:
            return unresolved(f"{item['part']} needs a published {', '.join(missing)} for the motor model.")
        torque, unit = values["stall_torque"]
        if unit not in TORQUE_UNITS:
            return unresolved(f"{item['part']} gives stall torque in {unit!r}, which Mango cannot convert.")
        stall_a, no_load_a = values["stall_current"][0], values["no_load_current"][0]
        if not 0 < no_load_a < stall_a or torque <= 0:
            return unresolved(f"{item['part']} needs a stall current above its no-load current and a positive "
                              "stall torque.")
        joint = motion["joints"][spec["joint"]]
        # A positive count turns the joint by `direction`; the wheel then carries the robot along axis x up.
        roll = drive["wheel_diameter"] / 2 * sum(a * b for a, b in zip(_cross(joint["axis"], UP), forward))
        actuators.append({
            "id": item["id"],
            "part": item["part"],
            "part_number": record.get("part_number"),
            "side": next(side for side, key in sides.items() if key == item["id"]),
            "counts_per_rev": spec["counts_per_rev"],
            "mm_per_count": round(roll * spec["direction"] * 2 * math.pi / spec["counts_per_rev"], 12),
            "rated_v": values["voltage"][0],
            "no_load_rpm": values["no_load_speed"][0],
            "no_load_a": no_load_a,
            "stall_a": stall_a,
            "stall_nm": round(torque * TORQUE_UNITS[unit], 12),
        })
    rolling = (load or {}).get("rolling_coefficient")
    assumptions = [
        "Each motor is a brushed DC motor with Coulomb friction that reproduces its published no-load speed "
        "and current and its stall torque and current. Rotor and gearbox inertia are not published and are left out.",
        "Wheels roll without slipping on level ground. The robot is one rigid body with the estimated mass and "
        "yaw inertia.",
        "PWM is averaged over each period. The supply holds its recorded voltage.",
        "Encoders report the nearest whole count of the shaft position at the start of each tick, with no delay.",
    ]
    if rolling is None:
        assumptions.append("No rolling resistance is recorded, so none is modelled.")
    heading = math.degrees(math.atan2(forward[1], forward[0]))
    target = motion.get("target")
    return {
        "format_version": FORMAT,
        "status": "resolved",
        "reason": None,
        "supply_v": supply,
        "substeps": SUBSTEPS,
        "encoder": {"reading": "nearest", "delay_ticks": 0},
        "body": {
            "mass_kg": balance["total_g"] / 1000,
            "yaw_inertia_kg_m2": balance["inertia_kg_m2"],
            "yaw_inertia_range_kg_m2": balance.get("inertia_bounds_kg_m2"),
            "rolling_coefficient": rolling or 0.0,
        },
        "drive": {"track_mm": drive["track"], "wheel_diameter_mm": drive["wheel_diameter"]},
        "actuators": actuators,
        "start": {"x_mm": centre[0], "y_mm": centre[1], "heading_deg": heading},
        "tool": tool and {"part": tool["part"], "offset_mm": [tool["at"][0] - centre[0], tool["at"][1] - centre[1]]},
        "target": target and {"requirement": target["requirement"], "tolerance_mm": target["tolerance"],
                              "path": [list(p) for p in target["path"]]},
        "assumptions": assumptions,
    }


def dumps(plant):
    """Canonical bytes: sorted keys, two-space indent and a final newline."""
    import json

    return json.dumps(plant, indent=2, sort_keys=True) + "\n"


def from_run(project, candidate, contract):
    """The plant record for one reviewed run. Every input must match the run's manifest."""
    import hashlib
    import json

    from . import proposal

    base = proposal.load(project, candidate, measure=False)
    run = project / "runs" / base.run
    hashes = json.loads((run / "manifest.json").read_bytes())

    def verified(name):
        if name not in hashes:
            return None
        data = (run / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != hashes[name]:
            raise PlantError(f"{name} differs from run {base.run}")
        return json.loads(data)

    balance, load = verified("balance.json"), verified("source/extras/motion-load.json")
    record = derive(contract, base.plan, base.records, balance, load)
    record["source"] = {"candidate": candidate,
                        "files": {n: hashes[n] for n in ("balance.json", "source/extras/motion-load.json")
                                  if n in hashes}}
    return record


# ---- Closed loop ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Case:
    """One closed-loop case. Disturbances are applied one at a time."""
    name: str
    title: str
    ticks: int
    events: dict
    expect: str  # draw: finish on target. stop: fault and stop. catch: finish while the shape check fails
    silent: tuple = ()  # (actuator index, first tick) whose readings stop arriving
    reversed: tuple = ()  # Actuator indexes whose encoder counts the wrong way
    missed: tuple = ()  # (actuator index, first tick, counts) the encoder loses from that tick on
    blocked: tuple = ()  # (actuator index, first tick) whose wheel is held still from then on
    drag: float = 0.0  # Extra friction at every wheel, in multiples of the motor's own
    inertia: float = 1.0  # Scale mass and yaw inertia together.

    def build(self, plant):
        return model(plant, drag=self.drag, inertia=self.inertia)


@dataclass
class Result:
    trace: str  # Controller trace, in the ideal replay's columns
    world: str  # True pose and wheel state at each tick
    readings: list  # What each tick's sample delivered, None where no reading arrived
    path: list  # (seconds, x mm, y mm) of the tool after every plant step, from the start
    modes: list  # Controller mode after each tick
    faults: list  # Fault after each tick
    speeds: tuple  # Wheel speeds at the end, counts/s
    departure: dict | None = None  # First measured path excursion, at integration resolution


def run(config, plant, case, *, substeps=None, built=None, diagnose=False):
    """Close the loop for one case. Returns its controller trace, world trace and tool path.
    `built` replaces the plant's own model, for sensitivity studies."""
    m = built or case.build(plant)
    steps = substeps or plant["substeps"]
    seconds = config.tick_us / 1e6
    world = World(m)
    state = initial(config)
    trace, places = io.StringIO(), io.StringIO()
    writer, recorder = csv.writer(trace, lineterminator="\n"), csv.writer(places, lineterminator="\n")
    writer.writerow(replay_io.columns(config))
    recorder.writerow(world_columns(config))
    silent, blocked = dict(case.silent), dict(case.blocked)
    readings, modes, faults = [], [], []
    path = [(0.0, *world.tool())]
    target = plant.get("target") if diagnose and case.expect != "stop" else None
    departure = None
    for tick in range(case.ticks):
        counts = replay_io.observations(case, tick, map(reading, world.position), silent)
        recorder.writerow(replay_io.world_row(tick, world))
        state, result = step(state, tick, Sample(counts, case.events.get(tick, ())), config)
        writer.writerow(replay_io.row(config, tick, state, result, counts))
        readings.append(counts)
        modes.append(state.mode)
        faults.append(state.fault)
        active = [bool(d) or result.stop == "brake" for d in result.drive]
        held = [tick >= blocked.get(i, case.ticks) for i in range(2)]
        for k, point in enumerate(world.advance(result.drive, active, held, seconds, steps), 1):
            at = tick * seconds + k * seconds / steps
            path.append((at, *point))
            if target and departure is None and path_error(point, target["path"]) > target["tolerance_mm"]:
                x, y, yaw = world.pose
                departure = {"time_s": at, "x_mm": x, "y_mm": y, "heading_deg": math.degrees(m.start[2] + yaw),
                             "tool_x_mm": point[0], "tool_y_mm": point[1],
                             "counts": dict(zip(m.ids, world.position))}
    return Result(trace.getvalue(), places.getvalue(), readings, path, modes, faults, tuple(world.speed), departure)


def _segment(p, a, b):
    ab = (b[0] - a[0], b[1] - a[1])
    length = ab[0] ** 2 + ab[1] ** 2
    s = 0.0 if not length else max(0.0, min(1.0, ((p[0] - a[0]) * ab[0] + (p[1] - a[1]) * ab[1]) / length))
    return math.dist(p, (a[0] + s * ab[0], a[1] + s * ab[1]))


def path_error(point, points):
    """Distance in mm to the nearest segment of the requested path."""
    return min(_segment(point, a, b) for a, b in zip(points, points[1:]))


def shape(target, path):
    """Compare the traced tool path with the plan's target, independently of the controller.

    The tool must stay within tolerance of the target path, pass each of its points in order and
    end at the last one. Between two plant steps the tool moves at most `slack` mm, so a deviation
    could hide between samples by at most half that; it counts against the tolerance.
    """
    tolerance, points = target["tolerance_mm"], [tuple(p) for p in target["path"]]
    worst, when, slack = -1.0, 0.0, 0.0
    previous = path[0][1:]
    for t, x, y in path:
        slack = max(slack, math.dist((x, y), previous) / 2)
        previous = (x, y)
        miss = path_error((x, y), points)
        if miss > worst:
            worst, when = miss, t
    corners, index = [], 0
    for corner in points:
        closest, at = math.inf, None
        found = None
        for k in range(index, len(path)):
            distance = math.dist(path[k][1:], corner)
            if distance < closest:
                closest, at = distance, path[k][0]
            if distance <= tolerance:
                found = k
                break
        corners.append({"point": list(corner), "reached": found is not None, "closest_mm": round(closest, 6),
                        "at_s": round(path[found][0] if found is not None else at, 6)})
        if found is None:
            break
        index = found
    end = math.dist(path[-1][1:], points[-1])
    passed = worst + slack <= tolerance and all(c["reached"] for c in corners) and len(corners) == len(points) \
        and end <= tolerance
    return {"passed": passed, "worst_mm": round(worst, 6), "worst_s": round(when, 6), "slack_mm": round(slack, 6),
            "end_mm": round(end, 6), "tolerance_mm": tolerance, "corners": corners}


# ---- Standard cases and their checks ---------------------------------------------------------------

LOST_TOLERANCES = 3  # The lost-count case hides this many target tolerances of travel from the encoders
DRAG = 0.5  # Extra friction in the drag case, in multiples of the motor's own
HEAVY = 4  # Inertia multiple in the heavy case. Rotor and gearbox inertia are not published.


def cases(config, plant):
    """The standard closed-loop cases. Disturbances land in the middle of the first real move."""
    index = next((i for i, m in enumerate(config.program) if any(m.counts)), 0)
    begin = 1 + sum(m.ticks for m in config.program[:index])
    mid = begin + config.program[index].ticks // 2
    total = sum(m.ticks for m in config.program)
    room = 1 + total + len(config.program) * config.settle + config.timeout
    watch = config.timeout + 10  # A stop case must fault within the feedback timeout; then it must stand still
    start = {1: ("start",)}
    target = plant.get("target")
    shown = "traces the target" if target else "finishes"
    found = [
        Case("nominal", f"Runs the plan and {shown}", room, start, "draw"),
        Case("heavy", f"Still {shown} with {HEAVY} times the robot's inertia", room, start, "draw", inertia=HEAVY),
        Case("drag", f"Still {shown} with {DRAG:.0%} more friction than the motor's ratings", room, start, "draw",
             drag=DRAG),
        Case("reversed", "A reversed encoder stops the robot", 1 + watch, start, "stop", reversed=(0,)),
        Case("blocked", "A jammed wheel stops the robot", mid + watch, start, "stop", blocked=((0, mid),)),
    ]
    if target:
        mm = min(abs(a["mm_per_count"]) for a in plant["actuators"])
        lost = math.ceil(LOST_TOLERANCES * target["tolerance_mm"] / mm)
        found.append(Case("missed", f"The shape check catches {LOST_TOLERANCES * target['tolerance_mm']:g} mm of "
                          "travel the encoders missed", room, start, "catch",
                          missed=tuple((i, mid, lost) for i in range(len(config.actuators)))))
    return found


def evaluate(config, plant, case, result):
    """Checks for one closed-loop run, from its traces and the plan's target. (id, passed, detail)."""
    seconds = config.tick_us / 1e6
    findings = []

    def add(key, passed, detail):
        findings.append((key, bool(passed), detail))

    fault = next(((t, f) for t, f in enumerate(result.faults) if f), None)
    done = next((t for t, mode in enumerate(result.modes) if mode == "done"), None)
    still = all(v == 0 for v in result.speeds)
    measured = shape(plant["target"], result.path) if plant.get("target") else None
    if case.expect == "draw":
        add("finished", done is not None and fault is None,
            f"Finished at {done * seconds:g} s" if done is not None and fault is None else
            f"Stopped with {fault[1]} at {fault[0] * seconds:g} s" if fault else "Did not finish")
        if measured:
            add("shape", measured["passed"],
                f"The tool stays within {measured['worst_mm']:.2f} mm of the target path "
                f"(tolerance {measured['tolerance_mm']:g} mm) and ends {measured['end_mm']:.2f} mm from its end.")
    elif case.expect == "stop":
        index, at = (case.reversed[0], 1) if case.reversed else case.blocked[0]
        wheel = config.actuators[index].id
        caught = fault is not None and fault[1].split(":")[-1] == wheel and fault[0] - at <= config.timeout
        add("detected", caught,
            f"{fault[1]} {(fault[0] - at) * seconds * 1000:g} ms after the "
            f"{'start' if case.reversed else 'wheel jammed'}, within the {config.timeout * seconds * 1000:g} ms "
            f"feedback timeout" if fault else "No fault")
        add("stopped", still and fault is not None, "Every wheel stands still afterwards" if still else
            "A wheel is still turning at the end")
    else:
        add("finished", done is not None and fault is None,
            "The controller finished: it cannot see counts the encoders never reported." if done is not None
            else "The controller did not finish")
        add("caught", measured is not None and not measured["passed"],
            f"The shape check fails, as it should: the tool strays {measured['worst_mm']:.2f} mm from the path "
            f"and ends {measured['end_mm']:.2f} mm from its end." if measured else "No target to check")
    after = None
    if case.expect == "stop" and fault:
        after = (fault[0] - ((case.reversed and 1) or case.blocked[0][1])) * seconds * 1000
    moved = math.dist(result.path[0][1:], result.path[-1][1:])
    return findings, {"fault": fault, "done": done, "shape": measured, "after_ms": after, "moved_mm": moved}


def study(contract, plant):
    """Every standard case, each repeated at half the plant step. Returns (report, traces)."""
    import hashlib

    from . import control

    if plant.get("status") != "resolved":
        return {"status": "skipped", "reason": plant.get("reason"), "cases": []}, {}
    config = control.load(contract)
    seconds = config.tick_us / 1e6
    traces, results = {}, []
    for case in cases(config, plant):
        built = case.build(plant)
        result = run(config, plant, case, built=built, diagnose=True)
        findings, facts = evaluate(config, plant, case, result)
        half = run(config, plant, case, substeps=2 * plant["substeps"], built=built)
        half_findings, half_facts = evaluate(config, plant, case, half)
        # The loop is hybrid: a step-size difference can flip one encoder count, and the integer
        # controller then takes a different, equally valid branch, so the worst deviation does not
        # converge with the step. The verdicts must not change, and the larger deviation is reported.
        same = [ok for _, ok, _ in findings] == [ok for _, ok, _ in half_findings] and \
            (facts["fault"] or (None, None))[1] == (half_facts["fault"] or (None, None))[1] and \
            abs((facts["fault"] or (0,))[0] - (half_facts["fault"] or (0,))[0]) <= 1
        worst = facts["shape"]["worst_mm"] if facts["shape"] and case.expect != "stop" else None
        half_worst = half_facts["shape"]["worst_mm"] if worst is not None else None
        findings.append(("half_step", same,
                         "The same verdicts at half the plant step" + (
                             f": worst {worst:.3f} mm, then {half_worst:.3f} mm" if worst is not None else "")))
        name = f"traces/plant-{case.name}.csv"
        world = f"traces/plant-{case.name}-world.csv"
        traces[name], traces[world] = result.trace, result.world
        fault = facts["fault"]
        results.append({
            "name": case.name,
            "title": case.title,
            "expect": case.expect,
            "result": "pass" if all(ok for _, ok, _ in findings) else "fail",
            "ticks": case.ticks,
            "final_state": result.modes[-1],
            "fault": fault and fault[1],
            "fault_s": fault and round(fault[0] * seconds, 6),
            "finished_s": facts["done"] and round(facts["done"] * seconds, 6),
            "shape": facts["shape"],
            "departure": result.departure,
            "worst_mm": None if worst is None else max(worst, half_worst),
            "detected_after_ms": facts["after_ms"],
            "tool_moved_mm": round(facts["moved_mm"], 6),
            "disturbance": {key: value for key, value in (
                ("reversed", list(case.reversed)), ("blocked", [list(b) for b in case.blocked]),
                ("missed", [list(m) for m in case.missed]), ("drag", case.drag),
                ("inertia", case.inertia)) if value and value != 1},
            "trace": name,
            "trace_sha256": hashlib.sha256(result.trace.encode()).hexdigest(),
            "world": world,
            "world_sha256": hashlib.sha256(result.world.encode()).hexdigest(),
            "half_step": {"fault": half_facts["fault"] and half_facts["fault"][1],
                          "worst_mm": half_worst, "substeps": 2 * plant["substeps"]},
            "checks": [{"id": key, "result": "pass" if ok else "fail", "detail": detail}
                       for key, ok, detail in findings],
        })
    report = {
        "status": "run",
        "result": "pass" if all(r["result"] == "pass" for r in results) else "fail",
        "substeps": plant["substeps"],
        "cases": results,
    }
    return report, traces


def lines(plant, report):
    """Plain terminal lines for the closed-loop section."""
    if report["status"] != "run":
        return [f"  --    Not run on the motor model. {report['reason']}"]
    body = plant["body"]
    out = [f"  On the motor model  ·  {body['mass_kg'] * 1000:g} g robot, {plant['supply_v']:g} V, published "
           f"motor ratings  ·  repeated at half the step"]
    for case in report["cases"]:
        mark = "pass" if case["result"] == "pass" else "FAIL"
        note = ""
        if case["expect"] == "draw" and case["shape"] and case["result"] == "pass":
            note = f": {case['worst_mm']:.2f} mm from the path at worst"
        elif case["expect"] == "stop" and case["result"] == "pass":
            if case["disturbance"].get("reversed"):
                note = (f": caught after {case['detected_after_ms']:g} ms, {case['tool_moved_mm']:.1f} mm from "
                        "where it began")
            else:
                note = f": caught {case['detected_after_ms']:g} ms after it jams"
        elif case["expect"] == "catch" and case["shape"] and case["result"] == "pass":
            note = f": {case['worst_mm']:.2f} mm off the path"
        out.append(f"  {mark}  {case['title']}{note}")
        out.extend(f"        {c['detail']}" for c in case["checks"] if c["result"] == "fail")
    return out
