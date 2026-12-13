"""Validate the engineering plan before running any CAD code."""

import math
import re

# Formats this version reads and writes. Files without format_version are legacy 0.1.0 data.
PLAN_FORMAT = 1
REPORT_FORMAT = 1
RESERVED_PARTS = {"assembly", "format_version"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def format_version(data, name, supported):
    """Return a file's format, 0 for legacy. Refuse newer formats before reading anything else."""
    if not isinstance(data, dict) or "format_version" not in data:
        return 0
    version = data["format_version"]
    require(type(version) is int and version >= 1, f"{name} needs an integer format_version")
    if version > supported:
        raise ValueError(
            f"{name} uses format {version}, newer than this Mango reads ({supported}). "
            "Upgrade Mango to open this project. Nothing was changed."
        )
    return version


def number(value):
    return type(value) in (float, int) and math.isfinite(value)


def text(value):
    return isinstance(value, str) and bool(value.strip())


def identifier(value):
    return text(value) and re.fullmatch(r"[A-Za-z0-9_-]+", value)


def records(plan, key, *fields):
    items = plan.get(key)
    require(isinstance(items, list) and items, f"Expected a nonempty list of {key}")
    seen = set()
    for i, item in enumerate(items):
        require(isinstance(item, dict), f"Expected an object at {key}[{i}]")
        name = item.get("id")
        require(identifier(name), f"Use letters, digits, _ or - for {key}[{i}].id")
        require(name.casefold() not in seen, f"Duplicate {key} id: {name}")
        seen.add(name.casefold())
        for field in fields:
            require(text(item.get(field)), f"{name} needs {field}")
        yield item


def validate(plan):
    format_version(plan, "plan.json", PLAN_FORMAT)
    require(isinstance(plan, dict) and text(plan.get("name")), "Give the project a name")
    for key in ("assumptions", "interfaces"):
        values = plan.get(key)
        require(isinstance(values, list) and all(map(text, values)), f"Expected strings in {key}")
    params = plan.get("parameters")
    require(
        isinstance(params, dict) and all(identifier(k) and number(v) for k, v in params.items()),
        "parameters must map names to finite numbers",
    )
    requirements = {r["id"] for r in records(plan, "requirements", "text")}
    parts = {p["id"] for p in records(plan, "parts", "name", "material", "process")}
    reserved = RESERVED_PARTS & {p.lower() for p in parts}
    require(not reserved, f"{', '.join(sorted(reserved))} is a reserved part ID")
    for part in plan["parts"]:
        if "print_rotation_deg" in part:
            angles = part["print_rotation_deg"]
            require(
                isinstance(angles, list) and len(angles) == 3 and all(map(number, angles)),
                f"{part['id']} needs three print_rotation_deg angles in XYZ order",
            )
    if "build_volume_mm" in plan:
        bed = plan["build_volume_mm"]
        require(
            isinstance(bed, list) and len(bed) == 3 and all(number(n) and n > 0 for n in bed),
            "build_volume_mm needs three positive dimensions in XYZ order",
        )
        require(any("print_rotation_deg" in p for p in plan["parts"]), "Specify the printed parts")
    done = set()
    for feature in records(plan, "features", "operation"):
        deps = feature.get("depends_on")
        require(
            isinstance(deps, list) and all(text(dep) and dep in done for dep in deps),
            f"{feature['id']} must only depend on earlier features",
        )
        done.add(feature["id"])

    covered = set()
    size_checked = False
    for check in records(plan, "checks", "requirement", "kind"):
        name, kind, req = check["id"], check["kind"], check["requirement"]
        require(
            name.lower() not in ("interference", "topology") and not name.lower().startswith("bed_"),
            f"Reserved check ID {name}",
        )
        require(req in requirements, f"{name} refers to unknown requirement {req}")
        covered.add(req)
        if kind == "review":
            require(text(check.get("method")), f"Give {name} a manual review method")
            continue
        if kind == "size":
            require(
                check.get("part") in parts | {"assembly"} and check.get("axis") in ("x", "y", "z"),
                f"{name} needs a part or assembly and axis x, y or z",
            )
            size_checked = True
        elif kind == "gap":
            a, b = check.get("a"), check.get("b")
            require(a in parts and b in parts and a != b, f"{name} needs two different parts a and b")
        elif kind == "mass":
            for part in plan["parts"]:
                weights = [part[k] for k in ("mass_g", "density_g_cm3") if k in part]
                require(
                    len(weights) == 1 and number(weights[0]) and weights[0] > 0,
                    f"{part['id']} needs either positive mass_g or density_g_cm3",
                )
        else:
            raise ValueError(f"{name} has unknown check kind {kind}")
        bounds = [check[key] for key in ("min", "max") if key in check]
        require(
            bounds and all(number(x) and x >= 0 for x in bounds) and bounds == sorted(bounds),
            f"{name} needs nonnegative min and/or max in order",
        )

    require(size_checked, "Define at least one size check on the exported geometry")
    require(covered == requirements, f"Missing checks for {sorted(requirements - covered)}")
