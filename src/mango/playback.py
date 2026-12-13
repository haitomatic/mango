"""Read a run's recorded motion for playback. Data checks only: no project code, CAD or replay.

A build saves the replay as simulation.json, which names the plan and STEP it used, and trace.csv,
one row per sample. This module checks both against the run's manifest and plan, then returns the
samples with what a viewer needs to place every part at any time: the drive centre and heading
from the trace, and each part's chain of revolute joints from the saved plan.

Placement uses the simulator's own rule: a part moves with the body, then with each joint between
it and the base. When the plan has a tool, placement must reproduce the recorded tool position at
every sample, or the result offers paths only. Without a tool the trace offers nothing to check it
against, and the result says so.
"""

import csv
import io
import math

from . import skill_module

FORMAT = 1
SIMULATOR = "Mango kinematic replay"
VERSIONS = (1,)  # simulate.VERSION values whose trace columns this module reads
MAX_TRACE_BYTES = 16 * 1024 * 1024
MAX_SAMPLES = 200_000
DIGITS = 6  # simulate.number() writes six decimals
AGREE_MM = 2e-5  # Reconstruction against the recorded tool. Rounding alone stays below 1e-5.
INPUTS = ("source/plan.json", "assembly.step")


class Unavailable(ValueError):
    """The run's motion record cannot be played. The reason is safe to show."""


def require(condition, reason):
    if not condition:
        raise Unavailable(reason)


def columns(spec):
    """The trace header simulate.trace() writes for this resolved motion section."""
    names = ["time_s", "x_mm", "y_mm", "heading_deg"]
    if spec["tool"]:
        names += ["tool_x_mm", "tool_y_mm"]
        if spec["target"]:
            names.append("path_error_mm")
    revolute = [key for key, joint in spec["joints"].items() if joint["type"] == "revolute"]
    return names + [f"{key}_deg" for key in revolute]


def chains(spec, parts):
    """For each part, the revolute joints that move it relative to the body, base outwards."""
    joints = spec["joints"]
    parents = {joint["child"]: key for key, joint in joints.items()}
    found = {}
    for part in parts:
        chain, current = [], part
        while current in parents:
            key = parents[current]
            if joints[key]["type"] == "revolute":
                joint = joints[key]
                chain.append({"joint": key, "axis": list(joint["axis"]), "origin": list(joint["origin"])})
            current = joints[key]["parent"]
        if chain:
            found[part] = chain[::-1]
    return found


def read_trace(data, names, samples):
    """Decode trace.csv into one list per column, refusing anything a build could not have written."""
    require(len(data) <= MAX_TRACE_BYTES, "trace.csv is larger than any supported replay")
    require(0 < samples <= MAX_SAMPLES, "simulation.json records an unsupported number of samples")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise Unavailable("trace.csv is not text") from None
    rows = csv.reader(io.StringIO(text, newline=""))
    require(next(rows, None) == names, "trace.csv columns do not match the saved plan")
    values = {name: [] for name in names}
    count = 0
    for row in rows:
        count += 1
        require(count <= samples and len(row) == len(names), "trace.csv rows do not match simulation.json")
        for name, cell in zip(names, row):
            try:
                number = float(cell)
            except ValueError:
                raise Unavailable(f"trace.csv has a non-numeric {name}") from None
            require(math.isfinite(number), f"trace.csv has a non-finite {name}")
            values[name].append(number)
    require(count == samples, "trace.csv rows do not match simulation.json")
    times = values["time_s"]
    require(times[0] == 0, "trace.csv does not start at 0 s")
    require(all(a < b for a, b in zip(times, times[1:])), "trace.csv times are not in order")
    return values


def turn(axis, angle, origin):
    """The rotation about the line through origin along a unit axis, as (r, t) with x -> r x + t."""
    x, y, z = axis
    c, s = math.cos(angle), math.sin(angle)
    k = 1 - c
    r = (
        c + x * x * k, x * y * k - z * s, x * z * k + y * s,
        y * x * k + z * s, c + y * y * k, y * z * k - x * s,
        z * x * k - y * s, z * y * k + x * s, c + z * z * k,
    )  # fmt: skip
    return r, tuple(o - sum(r[3 * i + j] * origin[j] for j in range(3)) for i, o in enumerate(origin))


def apply(transform, p):
    r, t = transform
    return tuple(sum(r[3 * i + j] * p[j] for j in range(3)) + t[i] for i in range(3))


def place(trace, index, chain, point):
    """Where point on a part is at one sample, in the assembly frame of the zero pose."""
    for link in reversed(chain):  # The joint nearest the part turns it first
        angle = math.radians(trace[link["joint"] + "_deg"][index])
        point = apply(turn(link["axis"], angle, link["origin"]), point)
    yaw = math.radians(trace["heading_deg"][index] - trace["heading_deg"][0])
    start = (trace["x_mm"][0], trace["y_mm"][0], 0.0)  # The drive centre at t = 0
    body = turn((0.0, 0.0, 1.0), yaw, start)
    moved = apply(body, point)
    return (
        moved[0] + trace["x_mm"][index] - start[0],
        moved[1] + trace["y_mm"][index] - start[1],
        moved[2],
    )


def agreement(trace, spec, found):
    """The largest distance between the reconstructed and the recorded tool position, in mm."""
    tool = spec["tool"]
    chain = found.get(tool["part"], [])
    worst = 0.0
    for i in range(len(trace["time_s"])):
        x, y, _ = place(trace, i, chain, tool["at"])
        worst = max(worst, math.hypot(x - trace["tool_x_mm"][i], y - trace["tool_y_mm"][i]))
    return worst


def marks(record, spec):
    """Labelled instants: target corners when the record has them, and each timed failure."""
    metrics = record.get("metrics") or {}
    found = []
    corners = (metrics.get("motion_corners") or {}).get("corners") or []
    for index, corner in enumerate(corners, 1):
        at = corner.get("at_s") if isinstance(corner, dict) else None
        if isinstance(at, (int, float)) and math.isfinite(at):
            label = f"Corner {index}" + ("" if corner.get("reached") else " (missed)")
            found.append({"at_s": at, "label": label, "kind": "corner"})
    for key, data in metrics.items():
        at = data.get("failed_at_s") if isinstance(data, dict) else None
        if isinstance(at, (int, float)) and math.isfinite(at):
            found.append({"at_s": at, "label": f"{key} fails", "kind": "failure", "check": key})
    return sorted(found, key=lambda m: (m["at_s"], m["kind"] != "failure"))


def recorded(record, trace_data, plan, hashes):
    """The playback payload for one run, or Unavailable with a reason a reviewer can act on."""
    supported = isinstance(record, dict) and record.get("format_version") == 1
    require(supported, "simulation.json has an unsupported format")
    simulator = record.get("simulator") or {}
    require(
        simulator.get("name") == SIMULATOR and simulator.get("version") in VERSIONS,
        "simulation.json was written by an unsupported simulator",
    )
    inputs = record.get("inputs") or {}
    for name in INPUTS:
        require(name in hashes and inputs.get(name) == hashes[name], f"simulation.json does not match {name}")
    try:
        spec = skill_module("plan").motion(plan)
    except (ValueError, KeyError, TypeError) as exc:
        raise Unavailable(f"The saved plan's motion section cannot be read: {exc}") from None
    require(spec and spec["commands"], "The saved plan has no motion commands")
    names = columns(spec)
    samples = record.get("samples")
    require(isinstance(samples, int), "simulation.json does not record its sample count")
    trace = read_trace(trace_data, names, samples)
    duration = record.get("duration_s")
    require(
        isinstance(duration, (int, float)) and abs(trace["time_s"][-1] - duration) <= 10 ** -DIGITS,
        "trace.csv does not end at the recorded duration",
    )
    found = chains(spec, [part["id"] for part in plan["parts"]])
    placement = {"status": "unchecked", "worst_mm": None}
    if spec["tool"]:
        worst = agreement(trace, spec, found)
        # A mismatch means this module and the simulator disagree. Show paths only, never a guess.
        placement = {"status": "checked" if worst <= AGREE_MM else "mismatch", "worst_mm": round(worst, 9)}
    target = spec["target"]
    return {
        "format_version": FORMAT,
        "available": True,
        "units": {"time": "s", "length": "mm", "angle": "deg"},
        "simulator": {"name": simulator["name"], "version": simulator["version"]},
        "duration_s": duration,
        "timestep_s": record.get("timestep_s"),
        "samples": samples,
        "channels": names,
        "trace": trace,
        "tool": {"part": spec["tool"]["part"], "at": list(spec["tool"]["at"])} if spec["tool"] else None,
        "target": {
            "requirement": target["requirement"],
            "tolerance_mm": target["tolerance"],
            "path": [list(p) for p in target["path"]],
        } if target else None,
        "chains": found,
        "placement": placement,
        "marks": marks(record, spec),
        "assumptions": list(record.get("assumptions") or []),
    }
