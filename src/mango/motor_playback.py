"""Translate recorded motor runs into Studio channels without rerunning physics."""
import json
import math

from . import control, control_replay, diagnosis, plant, playback, skill_module
from .playback import require

ROOT = "verification/control/"
REPORT = ROOT + "controller-report.json"
WORLD = "traces/plant-nominal-world.csv"


def nominal(plan, hashes, read):
    """Only fixed artifact names may be read. Missing optional studies keep ideal playback."""
    if REPORT not in hashes:
        return None
    report = json.loads(read(REPORT))
    loop = report["closed_loop"]
    if loop["status"] == "skipped":
        return None
    require(loop["status"] == "run" and hashes.get(ROOT + "controller.json") == report["contract_sha256"]
            and hashes.get(ROOT + "plant.json") == loop["plant_sha256"], "Motor study differs from its inputs")
    config = control.load(json.loads(read(ROOT + "controller.json")))
    require(config.candidate == report["candidate"], "Motor replay belongs to another controller")
    spec = skill_module("plan").motion(plan)
    cases = {case["name"]: case for case in loop["cases"]}
    require("nominal" in cases and len(cases) == len(loop["cases"]), "Invalid motor cases")
    runs = {}
    for name in diagnosis.LABELS:
        case = cases.get(name)
        if case is None or (name != "nominal" and case["expect"] == "draw" and case["result"] == "pass"):
            continue
        path = f"traces/plant-{name}"
        require(case["world"] == path + "-world.csv"
                and hashes.get(ROOT + case["world"]) == case["world_sha256"], "Motor trace differs from study")
        fault_tick = None
        if case["fault"]:
            require(case["trace"] == path + ".csv" and hashes.get(ROOT + case["trace"]) == case["trace_sha256"],
                    "Controller trace differs from study")
            rows = control_replay.read(read(ROOT + path + ".csv").decode())
            fault_tick = next((i for i, row in enumerate(rows) if row["fault"]), None)
            require(fault_tick is not None and len(rows) == case["ticks"]
                    and rows[fault_tick]["tick"] == str(fault_tick) and rows[fault_tick]["fault"] == case["fault"]
                    and round(fault_tick * config.tick_us / 1e6, 6) == case["fault_s"], "Fault tick mismatch")
        runs[name] = _record(plan, spec, config, case, read(ROOT + path + "-world.csv"), fault_tick)
    model = runs.pop("nominal")
    model["tests"] = [run for run in runs.values() if run["marks"]]
    return model


def _record(plan, spec, config, case, data, fault_tick):
    count = case["ticks"]
    require(type(count) is int and count > 1, "Invalid motor sample count")
    world = playback.read_trace(data, plant.world_columns(config), count, clock="tick")
    require(all(tick == i for i, tick in enumerate(world["tick"])), "Missing motor ticks")
    step = config.tick_us / 1_000_000
    # The fault-watch window often continues after rest. Keep all movement and
    # the final stationary sample, even if the wheels coast after completion.
    end = case["finished_s"]
    if end is not None and fault_tick is None:
        require(playback.finite(end) and 0 < end <= round((count - 1) * step, 6), "Invalid finish time")
        minimum = 1 + round(end / step)
        channels = [values for name, values in world.items() if name != "tick"]
        while count > minimum and all(values[count - 1] == values[count - 2] for values in channels):
            count -= 1
    trace = {"time_s": [round(i * step, 6) for i in range(count)]}
    for name in ("x_mm", "y_mm", "heading_deg"):
        trace[name] = world[name][:count]
    for actuator in config.actuators:
        drive = spec["actuators"][actuator.id]
        scale = 360 * drive["direction"] / drive["counts_per_rev"]
        trace[drive["joint"] + "_deg"] = [v * scale for v in world[actuator.id + ".position"][:count]]
    placement = {"status": "unchecked", "worst_mm": None}
    if spec["tool"]:
        trace["tool_x_mm"] = world["tool_x_mm"][:count]
        trace["tool_y_mm"] = world["tool_y_mm"][:count]
        if spec["target"]:
            points = spec["target"]["path"]
            trace["path_error_mm"] = [plant.path_error(p, points)
                                      for p in zip(trace["tool_x_mm"], trace["tool_y_mm"])]
        if case.get("departure") and fault_tick is None:
            diagnosis.insert_departure(trace, spec, case["departure"])
        chains = playback.chains(spec, [part["id"] for part in plan["parts"]])
        worst = playback.agreement(trace, spec, chains)
        # World coordinates and heading are rounded to three decimals each.
        x, y = spec["tool"]["at"][:2]
        radius = math.hypot(x - trace["x_mm"][0], y - trace["y_mm"][0])
        require(worst <= .003 + radius * math.radians(.001), "Motor trace and tool position disagree")
        placement = {"status": "checked", "worst_mm": worst}
    require(set(trace) == set(playback.columns(spec)), "Unsupported motor replay joints")
    mark = diagnosis.incident(case, spec, trace, fault_tick)
    return {"trace": trace, "duration_s": trace["time_s"][-1], "samples": len(trace["time_s"]),
            "timestep_s": step, "placement": placement, "marks": [mark] if mark else []}
