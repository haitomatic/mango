"""Measure only the exported assembly, independently of the design program."""

from itertools import combinations
from math import dist, hypot, isfinite

import build123d as cad
from plan import motion, require

# Motion data must describe the exported solids. They are exact, so allow kernel rounding only.
MOTION_TOLERANCE = 0.01


def robust_gap(a, b, spacing=0.3):
    """Closest distance between two solids. HAITO FORK: OpenCascade's minimizer sometimes returns exactly 0 (with identical closest points) for
    separated solids when a large planar face meets a B-spline surface (seen: a printed part vs a propeller). When that happens and the shapes
    are clearly apart on a dense tessellation, report the tessellated distance MINUS the sampling spacing, so it can only under-report the gap."""
    d = a.distance_to(b)
    if d > 1e-9:
        return d
    try:
        import numpy as np
        from scipy.spatial import cKDTree

        def cloud(shape):
            v, t = shape.tessellate(0.05, 0.2)
            v = np.array([[p.X, p.Y, p.Z] for p in v]) if len(v) and hasattr(v[0], "X") else np.asarray(v, dtype=float)
            t = np.asarray(t, dtype=int)
            pts = [v]
            for tri in t:
                p0, p1, p2 = v[tri[0]], v[tri[1]], v[tri[2]]
                edge = max(np.linalg.norm(p1 - p0), np.linalg.norm(p2 - p1), np.linalg.norm(p0 - p2))
                n = int(min(max(edge / spacing, 1), 60))
                if n > 1:
                    for i in range(n + 1):
                        for j in range(n + 1 - i):
                            if i + j:
                                pts.append((p0 + (p1 - p0) * (i / n) + (p2 - p0) * (j / n))[None, :])
            return np.vstack(pts)

        ca, cb = cloud(a), cloud(b)
        near = cKDTree(cb).query(ca)[0].min()
        if near > 3 * spacing:
            return float(near - spacing)
    except Exception:
        pass
    return d


def measure(check, plan, parts, assembly):
    kind = check["kind"]
    if kind == "size":
        key, axis = check["part"], check["axis"]
        shape = assembly if key == "assembly" else parts[key]
        return f"{key} along {axis.upper()}", getattr(shape.bounding_box().size, axis.upper()), "mm"
    if kind == "gap":
        a, b = check["a"], check["b"]
        return f"{a} to {b}", robust_gap(parts[a], parts[b]), "mm"
    if kind == "mass":
        total = sum(
            p["mass_g"] if "mass_g" in p else parts[p["id"]].volume * p["density_g_cm3"] / 1000
            for p in plan["parts"]
        )
        return "Estimated assembly mass", total, "g"
    raise ValueError(f"Unsupported measurement {kind}")


def point(values):
    return "(" + ", ".join(f"{v:g}" for v in values) + ")"


def motion_checks(plan, parts, assembly):
    """Compare the declared wheels, ground contacts and tool with the exported solids."""
    spec = motion(plan)
    if spec is None:
        return []
    rows = []

    def row(key, ok, detail):
        rows.append({"id": f"motion_{key}", "status": "pass" if ok else "fail", "detail": detail})

    drive = spec["drive"]
    if drive:
        centres = {}
        size = drive["wheel_diameter"]
        for side in ("left", "right"):
            joint = spec["joints"][drive[side]]
            wheel = parts[joint["child"]]
            # Look along the declared axle from the joint origin, with local X pointing up.
            axle = cad.Plane(origin=joint["origin"], z_dir=joint["axis"], x_dir=(0, 0, 1))
            box = axle.to_local_coords(wheel).bounding_box()
            centre = box.center()
            off_axis, along = hypot(centre.X, centre.Y), centre.Z
            low = wheel.bounding_box().min.Z
            centres[side] = tuple(axle.from_local_coords(centre))
            ok = (
                off_axis <= MOTION_TOLERANCE
                and abs(along) <= MOTION_TOLERANCE
                and all(abs(d - size) <= MOTION_TOLERANCE for d in (box.size.X, box.size.Y))
                and abs(low) <= MOTION_TOLERANCE
            )
            row(
                f"drive_{side}",
                ok,
                f"{joint['child']} on {drive[side]} measures {box.size.X:.3f} × {box.size.Y:.3f} mm "
                f"across the axle (wheel_diameter {size:g} mm). Its centre is {off_axis:.3f} mm off "
                f"the axle and {along:+.3f} mm along it. Lowest point Z {low:.3f} mm.",
            )
        track = dist(centres["left"], centres["right"])
        row(
            "track",
            abs(track - drive["track"]) <= MOTION_TOLERANCE,
            f"Wheel centres measured {track:.3f} mm apart (track {drive['track']:g} mm)",
        )
    for key, contact in spec["contacts"].items():
        gap = parts[contact["part"]].distance_to(cad.Vector(*contact["at"]))
        row(
            f"contact_{key}",
            gap <= MOTION_TOLERANCE,
            f"{contact['part']} is {gap:.3f} mm from ground contact {key} at {point(contact['at'])}",
        )
    if spec["tool"]:
        tool = spec["tool"]
        gap = parts[tool["part"]].distance_to(cad.Vector(*tool["at"]))
        detail = f"{tool['part']} is {gap:.3f} mm from the tool point {point(tool['at'])}"
        row("tool", gap <= MOTION_TOLERANCE, detail)
    low = assembly.bounding_box().min.Z
    row(
        "ground",
        abs(low) <= MOTION_TOLERANCE,
        f"The zero pose rests on the ground plane. Lowest point Z {low:.3f} mm.",
    )
    return rows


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

    results.extend(motion_checks(plan, parts, assembly))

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
