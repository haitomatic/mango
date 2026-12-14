"""Local M3.2E, M4A and M4B acceptance check. Vendor models and resulting projects stay outside git."""

import argparse
import asyncio
import csv
import hashlib
import json
import math
import tempfile
from collections import Counter
from itertools import product
from pathlib import Path

from mango import DOODLE, control, control_replay, firmware, firmware_build, reference_drive, runner, workflow


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def rows(path):
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def near(actual, expected, label, tolerance=0.001):
    require(len(actual) == len(expected) and all(
        abs(a - b) <= tolerance for a, b in zip(actual, expected)
    ), f"{label}: expected {expected}, got {actual}")


def geometry(run, board, power, checks, ids):
    import build123d as cad

    assembly = cad.import_step(run / "assembly.step")
    parts = {part.label: part for part in assembly.children}
    require(len(assembly.children) == len(ids) and parts.keys() == ids, "STEP instances")
    boxes = {key: part.bounding_box() for key, part in parts.items()}
    size = tuple(assembly.bounding_box().size)[:2]
    require(max(size) < 120, "R1 footprint")
    near(size, [checks[k]["value"] for k in ("width", "depth")], "R1 report")
    for side, x in (("left", -52), ("right", 52)):
        wheel = side + "_wheel"
        near(tuple(boxes[wheel].center()), (x, 0, 20), wheel)
        near(tuple(boxes[wheel].size), (8, 40, 40), wheel)
        near(tuple(boxes[side + "_motor"].size), (41.6, 13.6, 14.5), side)
        gap = parts[wheel].distance_to(parts["deck"])
        require(gap >= 2, "R2 wheel clearance")
        near([gap], [checks[side + "_clearance"]["value"]], wheel)
    near(tuple(boxes["marker"].size), (10, 10, 92), "R3 barrel")
    near(tuple(boxes["marker"].center()), (0, 0, 46), "R3 marker tip")
    dims = (12.7, 20.32, 3.3748) if board == "2130" else (10.16, 17.78, 2.816)
    near(tuple(boxes["driver"].size), dims, "driver")
    near(tuple(boxes["driver"].center())[:2], (29.35, 24.16), "driver datum")
    gap = parts["driver"].distance_to(parts["controller"])
    require(gap >= 3.5 - 1e-6, "R2 driver clearance")
    near([gap], [checks["driver_clearance"]["value"]], "driver clearance report")
    if power:
        near(tuple(boxes["regulator"].size), (15.24, 15.24, 5.5118), "boost")
        near(tuple(boxes["battery"].size), (51, 24, 8), "pack")
    return dict(footprint_mm=[round(x, 3) for x in size], driver_gap_mm=round(gap, 3))


def endpoints(board, power):
    # Independent of the slot resolver and the netlist generator.
    nets = {
        "return": ["battery.GND", "controller.GND", "driver.GND", "left_motor.GND", "right_motor.GND"],
        "encoder_supply": ["controller.3V3", "left_motor.VCC", "right_motor.VCC"],
        "system_supply": ["controller.VSYS"],
        "motor_supply": ["regulator.VOUT" if power else "battery.VOUT", "driver.VIN"],
    }
    if power:
        nets["return"].append("regulator.GND")
        nets["system_supply"].extend(["battery.VOUT", "regulator.VIN"])
    if board == "2135":
        nets["encoder_supply"].extend(["driver.VCC", "driver.MODE"])
    controls = ("IN1", "IN2") if board == "2130" else ("PHASE", "ENABLE")
    for side, channel, gp in (("left", "A", 2), ("right", "B", 4)):
        for i, control in enumerate(controls):
            encoder = "AB"[i]
            nets[f"{side}_control_{i+1}"] = [f"controller.GP{gp+i}", f"driver.{channel}{control}"]
            nets[f"{side}_winding_{i+1}"] = [f"driver.{channel}OUT{i+1}", f"{side}_motor.M{i+1}"]
            nets[f"{side}_encoder_{encoder}"] = [f"{side}_motor.{encoder}", f"controller.GP{gp+i+4}"]
    return nets


def wiring(run, motor, board, power):
    expected = endpoints(board, power)
    report = read(run / "electrical.json")
    require((report["motor_part_number"], report["driver_part_number"]) == (motor, board), "electrical SKU")
    for doc in (report, read(run / "source/extras/netlist.json")):
        require({k: sorted(v) for k, v in doc["nets"].items()} ==
                {k: sorted(v) for k, v in expected.items()}, "netlist mismatch")
    actual = Counter((r["net"], r["instance"] + "." + r["pin"]) for r in rows(run / "connections.csv"))
    require(actual == Counter((k, pin) for k, pins in expected.items() for pin in pins), "connections.csv")
    return {"endpoints": actual.total()}


def bom(run, motor, board, power, ids):
    quantities = rows(run / "quantities.csv")
    costs = rows(run / "costs.csv")
    items = rows(run / "BOM.csv")
    require(Counter(r["id"] for r in items) == Counter(ids), "BOM instances")
    names = {r["id"]: r["name"] for r in items}
    require(all(motor in names[side + "_motor"] for side in ("left", "right"))
            and board in names["driver"], "BOM part numbers")
    require(Counter(i for r in quantities for i in r["instances"].split()) == Counter(ids), "instance coverage")
    keys = ("id", "quantity", "instances", "part_number", "unit")
    require(Counter(tuple(r[k] for k in keys) for r in quantities) ==
            Counter(tuple(r[k] for k in keys) for r in costs), "costs vs quantities")
    lines = {r["id"]: r for r in costs}
    require(len(lines) == len(costs) and ("boost" in lines) == power, "duplicate or unexpected BOM line")
    expected = {"drive_motor": (motor, "left_motor right_motor"), "motor_driver": (board, "driver"),
                "battery_pack": ("SPMX8001S30" if power else "", "battery")}
    if power:
        expected["boost"] = ("4013", "regulator")
    for key, (sku, instances) in expected.items():
        r = lines[key]
        require((r["part_number"], r["instances"], int(r["quantity"])) ==
                (sku, instances, len(instances.split())), key)
    unknown = {r["id"] for r in costs if r["extended"] == "Unpriced"}
    require(unknown == set(read(run / "costs.json")["unpriced"]), "unpriced totals")
    for key, missing in (("drive_motor", motor == "5135"), ("motor_driver", board == "2135")):
        require((key in unknown) == missing == (lines[key]["unit_price"] == "Unpriced"), key + " price")
    return {"unpriced": len(unknown)}


def motion(run, plan, motor, checks):
    target = plan["motion"]["target"]
    path = target["path"]
    scale = 358.32 if motor == "5133" else 617.4
    require(plan["parameters"]["counts_per_rev"] == scale, "encoder scale")
    draw, turn = round(50 * scale / (40 * math.pi)), round(104 * scale / 160)
    commands = [c["counts"] for c in plan["motion"]["commands"]]
    require(commands == [dict(left_drive=draw, right_drive=draw), dict(left_drive=-turn, right_drive=turn)] * 4,
            "wheel travel")
    metrics = read(run / "simulation.json")["metrics"]
    corners = metrics["motion_corners"]["corners"]
    require([c["point"] for c in corners] == path and all(c["reached"] for c in corners), "R4 corners")
    # Distance to each axis-aligned side, including the segment ends.
    def distance(x, y):
        return min(math.hypot(max(min(a, c)-x, x-max(a, c), 0), max(min(b, d)-y, y-max(b, d), 0))
                   for (a, b), (c, d) in zip(path, path[1:]))
    trace = rows(run / "trace.csv")
    # Integrate the independently rounded wheel counts at every command boundary.
    x, y, heading = 0, 0, math.pi / 2
    step = 40 * math.pi / scale
    samples = {float(r["time_s"]): r for r in trace}
    for second in range(1, 9):
        if second % 2:
            x += draw * step * math.cos(heading)
            y += draw * step * math.sin(heading)
        else:
            heading += 2 * turn * step / 104
        near([float(samples[second][k]) for k in ("tool_x_mm", "tool_y_mm", "heading_deg")],
             [x, y, math.degrees(heading)], f"R4 pose at {second}s", 2e-6)
    worst = max(distance(float(r["tool_x_mm"]), float(r["tool_y_mm"])) for r in trace)
    require(worst <= target["tolerance"] and float(trace[-1]["time_s"]) == 8, "R4 path")
    near([worst, worst], [metrics["motion_path"]["worst_mm"], checks["motion_path"]["value"]], "R4 error", 2e-6)
    return {"worst_mm": metrics["motion_path"]["worst_mm"], "draw": draw, "turn": turn}


def energy(run, motor, board, power):
    require((run / "energy.json").exists() == power, "energy profile")
    if not power:
        return {}
    balance = read(run / "balance.json")
    result = read(run / "energy.json")
    load = result["assumptions"]
    require(result["status"] == "estimate" and result["inertia_source"] == "balance", "energy source")
    require(load["mass_kg"] * 1000 == balance["total_g"] == (150 if board == "2130" else 149.5)
            and load["yaw_radius_m"] == balance["yaw_radius_m"], "inconsistent inertia")
    near([result["inputs"][k] for k in ("no_load_speed", "stall_torque")],
         (720, 32.361945) if motor == "5133" else (420, 52.95591), "motor curve")
    return dict(mass_g=balance["total_g"], energy_mwh=[round(x * 1000, 6) for x in result["energy_wh"]])


def controller(project, candidate, board, power, draw, turn):
    """Replay the candidate's controller. Expected travel and pins come from this file, not the contract."""
    contract = control.from_run(project, candidate)
    require(contract["source"]["candidate"] == candidate, "controller source")
    require(contract["driver"]["control"] == ("in_in" if board == "2130" else "phase_enable"), "control scheme")
    travel = [(m["counts"]["left_drive"], m["counts"]["right_drive"]) for m in contract["program"]]
    require(travel == [(draw, draw), (-turn, turn)] * 4, "controller travel")
    nets = endpoints(board, power)
    for actuator, side in zip(contract["actuators"], ("left", "right")):
        pins = [nets[f"{side}_control_{n}"][0] for n in (1, 2)]
        encoders = [nets[f"{side}_encoder_{phase}"][1] for phase in "AB"]
        require((actuator["control"], actuator["feedback"]) == (pins, encoders), f"{side} controller pins")
    require(contract["supply"]["motor_v"] == (6 if power else None), "controller supply")
    report, traces = control_replay.replay(contract)
    require(report["result"] == "pass", "controller scenarios: " + ", ".join(
        c["detail"] for s in report["scenarios"] for c in s["checks"] if c["result"] == "fail"))
    nominal = control_replay.read(traces["traces/nominal.csv"])
    pins = {pin for a in contract["actuators"] for pin in a["control"]}
    behaviour = json.dumps([{k: v for k, v in row.items() if k not in pins} for row in nominal])
    return dict(controller_scope=report["scope"], controller_contract=report["contract_sha256"][:12],
                controller_motion=hashlib.sha256(behaviour.encode()).hexdigest()[:12],
                **compiled(project, candidate, contract, traces, nets))


def compiled(project, candidate, contract, traces, nets):
    """Generate the firmware, compile it for this computer and compare every trace with the replay."""
    again, binding = firmware.from_run(project, candidate)
    require(again == contract, "firmware contract")
    for side, actuator in (("left", "left_drive"), ("right", "right_drive")):
        gpio = [int(nets[f"{side}_control_{n}"][0].split(".GP")[1]) for n in (1, 2)]
        require(binding["control_gpio"][actuator] == gpio, f"{side} firmware GPIO")
    files = firmware.generate(contract, binding)
    board = not firmware_build.pico_tools()[1]
    with tempfile.TemporaryDirectory() as work:
        host, outputs = firmware_build.host(files, Path(work))
    require(host["result"] == "pass" and not host["diagnostics"], "firmware host build")
    for name, text in traces.items():
        require(outputs["build/" + name] == text, f"firmware {name}")
    result = dict(firmware_core=hashlib.sha256(files["src/mango_controller.c"].encode()).hexdigest()[:12],
                  firmware_host="pass", firmware_pico="not built")
    if board:
        record, _ = firmware_build.build(files, board=True)
        require(record["result"] == "pass", f"firmware Pico build: {(record['pico'] or {}).get('error')}")
        result["firmware_pico"] = (f"{record['pico']['memory']['flash_bytes']} B flash, "
                                   f"image {record['pico']['image']['sha256'][:12]}")
    return result


def audit(project, motor, board, power):
    reference_drive.validate_drive(project, workflow.session(project))
    snapshot = runner.snapshot(project)
    require(snapshot.candidate and snapshot.status == "review", "no current review candidate")
    run = snapshot.run
    plan = read(run / "source/plan.json")
    original = read(DOODLE / "plan.json")
    require(reference_drive.requirements(plan) == reference_drive.requirements(original), "original requirements")
    pins = reference_drive.models(dict(motor=motor, driver=board, power=power))
    for name, digest in pins.items():
        require(hashlib.sha256((run / "source" / name).read_bytes()).hexdigest() == digest, name)
    checks = {r["id"]: r for r in read(run / "report.json")["checks"]}
    for key in ("topology", "interference", "driver_clearance", "motion_path", "motion_corners",
                "electrical_connections", "shim_space", "barrel"):
        require(checks[key]["status"] == "pass", key)
    ids = {p["id"] for p in plan["parts"]}
    path = motion(run, plan, motor, checks)
    return dict(candidate=snapshot.candidate, **wiring(run, motor, board, power),
                **bom(run, motor, board, power, ids), **path,
                **controller(project, snapshot.candidate, board, power, path["draw"], path["turn"]),
                **energy(run, motor, board, power), **geometry(run, board, power, checks, ids))


async def main(args):
    gate = asyncio.Semaphore(args.jobs)
    results = {}

    async def one(motor, board, power):
        name = f"{motor}-{board}-" + ("power" if power else "drive")
        project = args.out / name
        async with gate:
            try:
                if not args.verify_only:
                    workflow.demo(project, args.cad_dir, motor=motor, board=board, power=power)
                    with (args.out / (name + ".log")).open("w") as log:
                        await workflow.resume(project, emit=lambda line: print(line, file=log, flush=True))
                results[name] = audit(project, motor, board, power)
            except Exception as exc:
                results[name] = {"error": str(exc)}
            print(name, results[name], flush=True)

    await asyncio.gather(*(one(*case) for case in product(("5133", "5135"), ("2130", "2135"), (False, True))))
    # A driver swap changes pin levels only: every other trace column must match.
    for motor, profile in product(("5133", "5135"), ("drive", "power")):
        pair = [results[f"{motor}-{board}-{profile}"] for board in ("2130", "2135")]
        if all("error" not in row for row in pair) and pair[0]["controller_motion"] != pair[1]["controller_motion"]:
            pair[1]["error"] = f"controller behaviour differs from the 2130 {profile} build"
    (args.out / "matrix.json").write_text(json.dumps(results, indent=2, sort_keys=True) + "\n")
    return int(any("error" in row for row in results.values()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=1)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--cad-dir", type=Path)
    mode.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("Choose at least one job")
    if not args.verify_only:
        args.out.mkdir(parents=True, exist_ok=False)
    raise SystemExit(asyncio.run(main(args)))
