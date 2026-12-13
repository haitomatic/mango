"""Mango model. Edit plan.json parameters and extras/geometry.json to change the assembly."""

import json
import math
import re
from pathlib import Path

# extras/geometry.json format this compiler reads. Files without format_version are legacy.
FORMAT = 1

_FIELDS = {
    "box": {"size", "corner_radius"},
    "sphere": {"radius"},
    "cylinder": {"radius", "height"},
    "cone": {"bottom_radius", "top_radius", "height"},
}


def _number(value, params, field):
    sign = 1
    if isinstance(value, str) and value.startswith(("$", "-$")):
        sign = -1 if value.startswith("-") else 1
        key = value.split("$", 1)[1]
        if key not in params:
            raise ValueError(f"{field} refers to unknown parameter {key!r}")
        value = params[key]
    if type(value) not in (int, float) or not -100000 <= value <= 100000:
        raise ValueError(f"{field} needs a finite number within ±100000 or a $parameter")
    return sign * value


def _step(step, params):
    if not isinstance(step, dict) or step.get("op", "add") not in ("add", "cut"):
        raise ValueError("expected an object with op add or cut")
    shape = step.get("shape")
    if not isinstance(shape, str) or shape not in _FIELDS:
        raise ValueError("shape must be box, cylinder, sphere or cone")
    unknown = step.keys() - _FIELDS[shape] - {"shape", "op", "at", "rotate"}
    if unknown:
        raise ValueError(f"unexpected {shape} fields {sorted(unknown)}")
    resolved = {"shape": shape, "op": step.get("op", "add")}
    for field in _FIELDS[shape] | {"at", "rotate"}:
        value = step.get(field)
        if field in ("at", "rotate", "size"):
            if field != "size" and field not in step:
                value = [0, 0, 0]
            if not isinstance(value, list) or len(value) != 3:
                raise ValueError(f"{field} needs [X, Y, Z]")
            resolved[field] = [_number(n, params, field) for n in value]
        else:
            if field == "corner_radius" and field not in step:
                value = 0
            resolved[field] = _number(value, params, field)

    if shape == "box":
        if min(resolved["size"]) <= 0:
            raise ValueError("box dimensions must be positive")
        if not 0 <= resolved["corner_radius"] < min(resolved["size"][:2]) / 2:
            raise ValueError("corner_radius must be nonnegative and smaller than half the XY sides")
    if shape == "cone":
        a, b = resolved["bottom_radius"], resolved["top_radius"]
        if a < 0 or b < 0 or a == b:
            raise ValueError("cone radii must be nonnegative and different")
    for field in ("radius", "height"):
        if field in resolved and resolved[field] <= 0:
            raise ValueError(f"{field} must be positive")
    return resolved


def parts(geometry):
    """Return the part recipes, refusing a format newer than this compiler."""
    if not isinstance(geometry, dict):
        raise ValueError("geometry must map 1 to 64 part IDs to their steps")
    version = geometry.get("format_version", FORMAT)
    if type(version) is not int or version < 1:
        raise ValueError("geometry format_version must be a positive integer")
    if version > FORMAT:
        raise ValueError(
            f"geometry.json uses format {version}, newer than this model reads ({FORMAT}). "
            "Upgrade Mango, then request a revision to refresh model.py."
        )
    return {key: spec for key, spec in geometry.items() if key != "format_version"}


def _resolve(geometry, params):
    geometry = parts(geometry)
    if not 1 <= len(geometry) <= 64:
        raise ValueError("geometry must map 1 to 64 part IDs to their steps")
    result = {}
    count = 0
    for key, spec in geometry.items():
        if not isinstance(spec, dict) or spec.keys() - {"steps", "color"}:
            raise ValueError(f"{key} expects steps and optional color")
        if "color" in spec and not re.fullmatch(r"#[0-9A-Fa-f]{6}", str(spec["color"])):
            raise ValueError(f"{key}.color needs #RRGGBB")
        steps = spec.get("steps")
        if not isinstance(steps, list) or not steps:
            raise ValueError(f"{key}.steps needs a nonempty list")
        count += len(steps)
        if count > 256:
            raise ValueError("Use at most 256 geometry steps across all parts")
        result[key] = []
        for i, step in enumerate(steps):
            try:
                resolved = _step(step, params)
                if i == 0 and resolved["op"] != "add":
                    raise ValueError("start with an add")
                result[key].append(resolved)
            except ValueError as exc:
                raise ValueError(f"{key}.steps[{i}] {exc}") from exc
    return result


def validate(geometry, params, part_ids: set[str]) -> None:
    """Check the full recipe before writing the project or loading the CAD kernel."""
    resolved = _resolve(geometry, params)
    if resolved.keys() != part_ids:
        missing = sorted(part_ids - resolved.keys())
        extra = sorted(resolved.keys() - part_ids)
        raise ValueError(f"Geometry part IDs differ from plan. Missing {missing}, extra {extra}")


def _primitive(step):
    import build123d as cad

    shape = step["shape"]
    if shape == "box":
        solid = cad.Box(*step["size"])
        if step["corner_radius"]:
            solid = cad.fillet(solid.edges().filter_by(cad.Axis.Z), step["corner_radius"])
    elif shape == "sphere":
        solid = cad.Sphere(step["radius"])
    elif shape == "cylinder":
        solid = cad.Cylinder(step["radius"], step["height"])
    else:
        solid = cad.Cone(step["bottom_radius"], step["top_radius"], step["height"])
    for axis, angle in zip((cad.Axis.X, cad.Axis.Y, cad.Axis.Z), step["rotate"]):
        if angle:
            solid = solid.rotate(axis, angle)
    return solid.translate(step["at"])


def build(params, *, source=None):
    """Create one placed solid per part ID from the validated data."""
    import build123d as cad

    path = (source or Path(__file__).parent) / "extras" / "geometry.json"
    geometry = parts(json.loads(path.read_text(encoding="utf-8")))
    solids = {}
    for key, steps in _resolve(geometry, params).items():
        body = None
        for i, step in enumerate(steps):
            try:
                piece = _primitive(step)
                if body is None:
                    body = piece
                elif step["op"] == "add":
                    body = body + piece
                else:
                    previous = body.volume
                    body = body - piece
                    if math.isclose(previous, body.volume, rel_tol=1e-12, abs_tol=1e-9):
                        raise ValueError("cut misses the part")
                if len(body.solids()) != 1:
                    raise ValueError("each step must leave one connected solid")
            except Exception as exc:
                raise ValueError(f"{key}.steps[{i}] {exc}") from exc
        if "color" in geometry[key]:
            body.color = cad.Color(geometry[key]["color"])
        solids[key] = body
    return solids
