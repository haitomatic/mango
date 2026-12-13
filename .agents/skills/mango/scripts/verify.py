"""Measure only the exported assembly, independently of the design program."""

from itertools import combinations
from math import isfinite

import build123d as cad
from plan import require


def measure(check, plan, parts, assembly):
    kind = check["kind"]
    if kind == "size":
        key, axis = check["part"], check["axis"]
        shape = assembly if key == "assembly" else parts[key]
        return f"{key} along {axis.upper()}", getattr(shape.bounding_box().size, axis.upper()), "mm"
    if kind == "gap":
        a, b = check["a"], check["b"]
        return f"{a} to {b}", parts[a].distance_to(parts[b]), "mm"
    if kind == "mass":
        total = sum(
            p["mass_g"] if "mass_g" in p else parts[p["id"]].volume * p["density_g_cm3"] / 1000
            for p in plan["parts"]
        )
        return "Estimated assembly mass", total, "g"
    raise ValueError(f"Unsupported measurement {kind}")


def print_parts(parts, plan):
    for spec in plan["parts"]:
        if "print_rotation_deg" not in spec:
            continue
        shape = parts[spec["id"]]
        for axis, angle in zip((cad.Axis.X, cad.Axis.Y, cad.Axis.Z), spec["print_rotation_deg"]):
            if angle:
                shape = shape.rotate(axis, angle)
        box = shape.bounding_box()
        yield spec["id"], shape.translate((-box.center().X, -box.center().Y, -box.min.Z))


def verify(step, plan):
    assembly = cad.import_step(step)
    parts = {shape.label: shape for shape in assembly.children}
    require(
        len(parts) == len(assembly.children) and set(parts) == {p["id"] for p in plan["parts"]},
        "STEP component labels differ from the parts list",
    )
    for key, shape in parts.items():
        require(
            isinstance(shape, cad.Solid)
            and shape.is_valid
            and isfinite(shape.volume)
            and shape.volume > 0,
            f"{key} is not a valid positive-volume solid",
        )
    require(assembly.is_valid, "Invalid STEP assembly")
    results = [{"id": "topology", "status": "pass", "detail": f"{len(parts)} valid solids"}]

    collisions = []
    boxes = {k: v.bounding_box() for k, v in parts.items()}
    for a, b in combinations(parts, 2):
        # Skip separated boxes. Touching faces are allowed. Only common volume counts.
        if any(hi <= lo for hi, lo in zip(boxes[a].max, boxes[b].min)) or any(
            hi <= lo for hi, lo in zip(boxes[b].max, boxes[a].min)
        ):
            continue
        overlap = sum(s.volume for s in parts[a].intersect(parts[b]) or [])
        require(isfinite(overlap), f"Could not measure interference between {a} and {b}")
        if overlap > 1e-6:
            collisions.append(f"{a} / {b} overlap by {overlap:.6g} mm³")
    results.append(
        {
            "id": "interference",
            "status": "fail" if collisions else "pass",
            "detail": ", ".join(collisions) or "No solid overlaps above 0.000001 mm³",
        }
    )
    if "build_volume_mm" in plan:
        bed = plan["build_volume_mm"]
        for key, shape in print_parts(parts, plan):
            dimensions = tuple(shape.bounding_box().size)
            fits = all(d <= limit + 1e-6 for d, limit in zip(dimensions, bed))
            size = " × ".join(f"{n:.6g}" for n in dimensions)
            limit = " × ".join(map(str, bed))
            results.append(
                {
                    "id": f"bed_{key}",
                    "status": "pass" if fits else "fail",
                    "detail": f"{key} in print orientation measures {size} mm (limit {limit} mm)",
                }
            )

    for check in plan["checks"]:
        row = {"id": check["id"], "requirement": check["requirement"]}
        if check["kind"] == "review":
            results.append(dict(row, status="manual", detail=check["method"]))
            continue
        label, value, unit = measure(check, plan, parts, assembly)
        require(isfinite(value), f"Non-finite measurement for {check['id']}")
        low, high = check.get("min", 0), check.get("max", float("inf"))
        passed = low - 1e-6 <= value <= high + 1e-6
        target = ", ".join(f"{k} {check[k]:g}" for k in ("min", "max") if k in check)
        results.append(
            dict(
                row,
                status="pass" if passed else "fail",
                value=value,
                unit=unit,
                detail=f"{label} measured {value:.7g} {unit} ({target} {unit})",
            )
        )
    return parts, results


def export_meshes(parts, plan, folder):
    for key, shape in print_parts(parts, plan):
        folder.mkdir(exist_ok=True)
        if not cad.export_stl(shape, folder / f"{key}.stl", tolerance=0.05):
            raise ValueError(f"Could not export {key}.stl")
