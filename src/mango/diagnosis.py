"""Locate a recorded motor incident. Expected disturbances are tests, not design failures."""
from bisect import bisect_left

from . import plant, playback
from .playback import require

LABELS = {"nominal": "Normal run", "heavy": "Extra weight", "drag": "Extra friction",
          "reversed": "Reversed sensor", "blocked": "Jammed wheel", "missed": "Lost wheel counts"}


def insert_departure(trace, spec, pose):
    """Insert the saved integration sample, including wheel angles, into the tick timeline."""
    at = round(pose["time_s"], 9)
    times = trace["time_s"]
    require(0 <= at <= times[-1] + times[1], "Path event outside the motor run")
    row = {k: pose[k] for k in ("x_mm", "y_mm", "heading_deg", "tool_x_mm", "tool_y_mm")}
    row["time_s"] = at
    row["path_error_mm"] = plant.path_error((row["tool_x_mm"], row["tool_y_mm"]), spec["target"]["path"])
    for key, drive in spec["actuators"].items():
        row[drive["joint"] + "_deg"] = pose["counts"][key] * 360 * drive["direction"] / drive["counts_per_rev"]
    require(all(playback.finite(v) for v in row.values())
            and row["path_error_mm"] > spec["target"]["tolerance"], "Invalid path departure")
    index = bisect_left(times, at)
    stop = index + int(index < len(times) and times[index] == at)
    for key, values in trace.items():
        values[index:stop] = [row[key]]


def incident(case, spec, trace, fault_tick):
    """One actionable stop per case. Never infer the cause from the shape alone."""
    name = case["name"]
    times = trace["time_s"]
    expected = case["result"] == "pass" and case["expect"] in ("stop", "catch")
    parts = []
    if fault_tick is not None:
        at = times[fault_tick]
        _, _, actuator = case["fault"].partition(":")
        drive = spec["actuators"].get(actuator)
        if drive:
            joint = drive["joint"]
            parts.append(spec["joints"][joint]["child"])
            side = "left" if spec["drive"]["left"] == joint else "right"
            if name == "blocked":
                message = f"The {side} wheel jammed. The controller stopped the drive."
            elif name == "reversed":
                message = f"The {side} wheel sensor reported motion in the wrong direction. The controller stopped the drive."
            else:
                message = f"The {side} wheel did not report the expected movement. The controller stopped the drive."
        else:
            message = "The controller stopped before the move finished."
    elif case.get("shape") and not case["shape"]["passed"] and case["expect"] != "stop":
        shape = case["shape"]
        parts.append(spec["tool"]["part"])
        limit = spec["target"]["tolerance"]
        at = next((t for t, error in zip(times, trace["path_error_mm"]) if error > limit), None)
        if at is not None:
            message = f"The tool moved outside the allowed {limit:g} mm path margin."
            if not case.get("departure"):
                message += " Showing the first saved pose outside the margin."
            if name == "missed":
                message = "The wheel sensors missed part of the movement. " + message
        else:
            corner = next((c for c in shape["corners"] if not c["reached"]), None)
            if corner:
                at = corner["at_s"]
                x, y = corner["point"]
                message = f"The tool missed the corner at ({x:g}, {y:g}) mm. Showing its nearest recorded approach."
            elif shape["end_mm"] > limit:
                at, message = times[-1], "The tool finished too far from its destination."
            else:
                at, message = shape["worst_s"], "The simulation could not confirm the path stayed within tolerance."
            at = min(times[-1], at)
    elif case["result"] == "fail":
        at = times[-1]
        message = "The test did not pass. No exact fault was recorded. Showing the final pose."
    else:
        return None
    return {"kind": "test" if expected else "failure", "first": True, "at_s": at,
            "label": LABELS[name], "diagnosis": message, "parts": parts}
