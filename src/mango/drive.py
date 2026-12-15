"""Drive catalog, pinned vendor geometry and comparisons against a reviewed assembly."""

import hashlib
import json
from math import isclose
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from . import skill_module


def _catalog():
    return json.loads(Path(__file__).with_name("drive.json").read_text(encoding="utf-8"))


def motor_numbers():
    return tuple(_catalog()["motor"]["variants"])


def drivers():
    """Every catalog motor driver, in a stable order."""
    data = _catalog()
    return [data["driver"], data["compact_driver"]]


def driver(number):
    for record in drivers():
        if number == record["number"]:
            return record
    raise ValueError("Unsupported driver")


def catalog(number="5133", *, board="2130"):
    """Resolve one SKU against its shared side-connector STEP and electrical ratings."""
    data = _catalog()
    data.pop("compact_driver")
    data["driver"] = driver(board)
    motor = data["motor"]
    variants = motor.pop("variants")
    if not isinstance(number, str) or number not in variants:
        raise ValueError("Unknown drive motor")
    motor.update(
        variants[number], name=f"Pololu {number}", part_number=number,
        specs=f"https://www.pololu.com/product/{number}/specs",
    )
    return data


def choices():
    motors = (catalog(number)["motor"] for number in motor_numbers())
    return [
        {"number": part["part_number"], "rpm": part["no_load_rpm"],
         "voltage": part["nominal_v"], "specs": part["specs"], "ratio": part["gear_ratio"]}
        for part in motors
    ]


def vendor_bytes(path, part):
    """Open only the identified vendor model. Never extract archive paths."""
    if "member" in part:
        with ZipFile(path) as archive:
            data = archive.read(part["member"])
    else:
        data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != part["step_sha256"]:
        raise ValueError(f"Unexpected STEP for {part['name']}. Review the vendor revision.")
    return data


def vendor_size(path, part):
    import build123d as cad

    data = vendor_bytes(path, part)
    with TemporaryDirectory() as directory:
        step = Path(directory) / "part.step"
        step.write_bytes(data)
        shape = cad.import_step(step)
        return [round(x, 4) for x in shape.bounding_box().size]


def compare(parts, slots, counts):
    """Test necessary conditions only. Dimensions are compared under axis permutations."""
    motor, driver = parts["motor"], parts["driver"]
    low, high = driver["supply_v"]
    expected = motor["gear_ratio"] * motor["encoder_counts_motor_rev"]
    current = motor["stall_a_estimate"]
    checks = {
        "supply_range": low <= motor["nominal_v"] <= high,
        "channel_count": len(slots) <= driver["channels"],
        "channel_current": current <= driver["continuous_a_per_channel"],
    }
    for name, dimensions in slots.items():
        scale = counts.get(name)
        checks[f"encoder_{name}"] = None if scale is None else isclose(scale, expected, abs_tol=0.01)
        checks[f"fit_{name}"] = all(
            actual <= limit + 0.01
            for actual, limit in zip(sorted(motor["step_mm"]), sorted(dimensions), strict=True)
        )
    return {
        "checks": checks,
        "motor_slots_mm": slots,
        "design_counts_per_rev": counts,
        "estimated_counts_per_output_rev": round(expected, 4),
        "combined_no_load_a": round(len(slots) * motor["no_load_a"], 4),
        "combined_stall_a_estimate": round(len(slots) * current, 4),
        "open": ["driver placement", "connector access", "supply capacity", "thermal and load analysis"],
    }


def study(project, cad_dir=None):
    import build123d as cad

    from . import runner

    snapshot = runner.snapshot(project)
    if snapshot.pending or not snapshot.candidate:
        raise ValueError("Finish a valid build before comparing the drive.")
    source = snapshot.run / "source"
    records = json.loads((source / "components.json").read_text(encoding="utf-8"))
    motor = next((r for r in records["components"] if r["id"] == "drive_motor"), None)
    if not motor or not motor.get("parts"):
        raise ValueError("Expected a drive_motor record with linked CAD parts.")
    number = motor.get("part_number")
    board = next((r.get("part_number") for r in records["components"] if r["id"] == "motor_driver"), None)
    parts = catalog(number if number in motor_numbers() else "5133", board=board or "2130")
    if cad_dir:
        for role, filename in (("motor", "motors.zip"), ("driver", "driver-2135.step" if board == "2135" else "driver.step")):
            part = parts[role]
            part["step_mm"] = vendor_size(cad_dir / filename, part)
    assembly = cad.import_step(snapshot.run / "assembly.step")
    slots = {
        p.label: [round(v, 4) for v in p.bounding_box().size]
        for p in assembly.children
        if p.label in motor["parts"]
    }
    if set(slots) != set(motor["parts"]):
        raise ValueError("Motor labels differ from the exported assembly.")
    plan = json.loads((source / "plan.json").read_text(encoding="utf-8"))
    motion = skill_module("plan").motion(plan) or {}
    counts = {a["part"]: a["counts_per_rev"] for a in motion.get("actuators", {}).values()}
    result = compare(parts, slots, counts)
    return dict(candidate=snapshot.candidate, reimported=bool(cad_dir), reference=parts, **result)
