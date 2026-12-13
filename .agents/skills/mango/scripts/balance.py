"""Static balance of a differential drive on a flat plane, in assembly coordinates."""

from itertools import product
from math import hypot, isfinite, sqrt

from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps


def geometry(solid):
    """Uniform volume centroid and mean squared distance to its own vertical axis."""
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(solid.wrapped, props)
    centre = list(props.CentreOfMass().Coord())
    return centre, props.MatrixOfInertia().Value(3, 3) / props.Mass()


def margin(point, triangle):
    """Minimum inward edge distance in millimetres. Negative means outside."""

    def cross(a, b, p):
        return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])

    area = cross(*triangle)
    if abs(area) < 1e-8:
        raise ValueError("Support contacts must form a triangle")
    sign = 1 if area > 0 else -1
    return min(
        sign * cross(a, b, point) / hypot(b[0] - a[0], b[1] - a[1])
        for a, b in zip(triangle, triangle[1:] + triangle[:1])
    )


def analyze(config, parts, records, replay):
    if (
        not isinstance(config, dict)
        or set(config) != {"format_version", "estimated_g", "extras_g"}
        or type(config["format_version"]) is not int
        or config["format_version"] != 1
        or not isinstance(config["estimated_g"], dict)
    ):
        raise ValueError("Expected balance.json format 1 with estimated_g and extras_g")
    estimates = config["estimated_g"]
    extra = config["extras_g"]
    if not set(estimates) <= parts.keys() or not all(
        type(v) in (float, int) and isfinite(v) and v > 0 for v in [*estimates.values(), extra]
    ):
        raise ValueError("Use positive gram estimates and existing CAD IDs in balance.json")
    spec = replay.spec
    drive = spec["drive"]
    if not drive or len(spec["contacts"]) != 1:
        raise ValueError("Balance needs two wheels and one additional support")
    axle = [spec["joints"][drive[side]]["origin"][:2] for side in ("left", "right")]
    triangle = axle + [next(iter(spec["contacts"].values()))["at"][:2]]
    origin = replay.centre
    items = {key: r for r in records["components"] for key in r["parts"]}
    lines = []
    for key, solid in parts.items():
        prop = items.get(key, {}).get("properties", {}).get("mass")
        grams = estimates.get(key)
        evidence = "estimated" if grams else "unknown"
        if prop and prop.get("value") and not prop["tolerance"] and prop["evidence"] != "estimate":
            grams, evidence = prop["value"], prop["source"]
        centre, local = geometry(solid)
        box = solid.bounding_box()
        lines.append(
            {
                "id": key,
                "mass_g": grams,
                "source": evidence,
                "centroid_mm": centre,
                "bounds_mm": [list(box.min), list(box.max)],
                "local_radius_sq_mm": local,
            }
        )
    missing = [r["id"] for r in lines if r["mass_g"] is None]
    report = {
        "format_version": 1,
        "parts": lines,
        "support_mm": triangle,
        "missing": missing,
        "extras_g": extra,
        "status": "unresolved",
        "sourced_g": sum(r["mass_g"] for r in lines if r["source"] not in ("estimated", "unknown")),
        "model": "Uniform solid centroids. Extras concentrated at the assembly box centre. "
        "Bounds allow redistribution inside each box at fixed scenario masses. "
        "Yaw axis through axle midpoint. Level ground, marker excluded as a support.",
    }
    if missing:
        return report
    bounds = [
        [fn(row["bounds_mm"][i][k] for row in lines) for k in range(3)]
        for i, fn in enumerate((min, max))
    ]
    bodies = lines + [
        {
            "mass_g": extra,
            "bounds_mm": bounds,
            "local_radius_sq_mm": 0,
            "centroid_mm": [(a + b) / 2 for a, b in zip(*bounds)],
        }
    ]
    total = sum(row["mass_g"] for row in bodies)

    def weighted(fn):
        return sum(row["mass_g"] * fn(row) for row in bodies)

    com = [weighted(lambda r, k=k: r["centroid_mm"][k]) / total for k in range(3)]
    envelope = [
        [weighted(lambda r, i=i, k=k: r["bounds_mm"][i][k]) / total for k in range(3)] for i in (0, 1)
    ]

    def squared(row, bound=None):
        if bound is None:
            return row["local_radius_sq_mm"] + sum(
                (row["centroid_mm"][k] - origin[k]) ** 2 for k in (0, 1)
            )
        result = 0
        for k in (0, 1):
            a, b = (end[k] - origin[k] for end in row["bounds_mm"])
            result += (max(a, -b, 0) if bound == 0 else max(abs(a), abs(b))) ** 2
        return result

    inertia = weighted(squared) * 1e-9
    report.update(
        status="estimate",
        total_g=total,
        centre_mm=com,
        centre_bounds_mm=envelope,
        inertia_kg_m2=inertia,
        yaw_radius_m=sqrt(inertia / (total / 1000)),
        inertia_bounds_kg_m2=[weighted(lambda r, i=i: squared(r, i)) * 1e-9 for i in (0, 1)],
        margin_mm=margin(com, triangle),
        margin_lower_mm=min(margin(p, triangle) for p in product(*list(zip(*envelope))[:2])),
    )
    return report


def summary(report):
    yield "## Static balance"
    yield ""
    yield "[Mass and geometry evidence](balance.json)"
    if report["missing"]:
        yield "Missing masses for " + ", ".join(report["missing"])
        return
    yield f"- Scenario mass {report['total_g']:.1f} g including {report['sourced_g']:.1f} g from component evidence"
    yield "- Centre of mass in mm (X, Y, Z) · " + ", ".join(f"{v:.2f}" for v in report["centre_mm"])
    yield f"- Yaw inertia {report['inertia_kg_m2']:.4g} kg m² about the axle midpoint"
    yield f"- Signed static margin {report['margin_mm']:.2f} mm · conservative lower bound {report['margin_lower_mm']:.2f} mm"
    yield ""
    yield report["model"] + " A nonpositive lower bound leaves stability unresolved."
