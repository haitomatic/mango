"""Check a proposed part against an immutable base run before anything is rebuilt.

Reading the base run is the only I/O: no Studio, project writes or network access. Every
check runs, so each failure stands on its own. A finding is pass, fail or unavailable. Only
a fail blocks the change. Unavailable means the evidence does not exist before a rebuild,
which then measures the real solids independently.
"""

import hashlib
import json
import re
from dataclasses import dataclass
from math import sqrt

from . import geometry, interfaces
from .runner import verify_evidence

PREVIEW_TAG = b'<script type="application/json" id="model">'
# Preview coordinates are rounded to 0.00001 mm and centred on an offset rounded to 0.000001 mm
BOUNDS_TOLERANCE_MM = 0.001
FRAME_TOLERANCE_MM = 0.1  # Preview tessellation tolerance
SUPPLY_PROPERTY = {"motor_supply": "voltage", "logic_supply": "logic_voltage"}
VOLTS = {"V": 1.0, "mV": 0.001}
RETURN = "return"
CONTROL = re.compile(r"\.control_[0-9]+$")
# Files a rebuild replaces for each kind of change, listed only when the base run has them
OUTPUTS = {
    "placement": ("assembly.step", "balance.json", "preview.html"),
    "part": ("BOM.csv", "assembly.step", "balance.json", "costs.csv", "costs.json", "preview.html",
             "quantities.csv", "source/components.json", "source/plan.json"),
    "wiring": ("connections.csv", "electrical.json", "source/extras/netlist.json", "wiring.svg"),
}


@dataclass(frozen=True)
class Base:
    run: str
    candidate: str
    plan: dict
    records: dict | None
    nets: dict
    bounds: dict | None  # part -> (minimum, maximum) corner in assembly mm, None without a preview frame
    files: frozenset
    slots: dict[str, interfaces.Slot] | None = None
    declaration: dict | None = None
    recipe: dict | None = None


def load(project, candidate, *, measure=True):
    """Read the reviewed run a proposal starts from. Every file must match its manifest."""
    match = re.fullmatch(r"([0-9]{3,})-([0-9a-f]{12})", candidate) if isinstance(candidate, str) else None
    if not match:
        raise ValueError("Expected a candidate ID")
    run = project / "runs" / match[1]
    if run.parent.is_symlink() or run.is_symlink() or (run / "manifest.json").is_symlink():
        raise ValueError("Expected a local run")
    listing = (run / "manifest.json").read_bytes()
    if hashlib.sha256(listing).hexdigest()[:12] != match[2]:
        raise ValueError(f"Run {match[1]} is not candidate {candidate}")
    hashes = json.loads(listing)
    verify_evidence(run, hashes)

    def read(name, *, verify_only=False):
        path = run / name
        if path.is_symlink() or any((run / parent).is_symlink() for parent in path.relative_to(run).parents):
            raise ValueError(f"Expected a local {name}")
        if verify_only:
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            data = None
        else:
            data = path.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
        if hashes.get(name) != digest:
            raise ValueError(f"{name} differs from run {match[1]}")
        return data

    optional = {name: json.loads(read(name)) if name in hashes else None
                for name in ("source/components.json", "source/extras/netlist.json")}
    netlist = optional["source/extras/netlist.json"] or {}
    plan = json.loads(read("source/plan.json"))
    declaration = "source/extras/interfaces.json"
    declared = json.loads(read(declaration), object_pairs_hook=interfaces.unique_pairs) if declaration in hashes else None
    slots = interfaces.bind(interfaces.slots(declared), plan) if declared is not None else None
    recipe_path = "source/extras/geometry.json"
    recipe = geometry.parts(json.loads(read(recipe_path))) if slots and recipe_path in hashes else None
    # Motor selection and acceptance checks need no mesh. Still verify the exact reviewed bytes.
    preview = read("preview.html", verify_only=not measure) if "preview.html" in hashes else None
    bounds = _bounds(preview) if preview is not None else None
    return Base(match[1], candidate, plan, optional["source/components.json"],
                netlist.get("nets") or {}, bounds, frozenset(hashes), slots, declared, recipe)


def _bounds(page):
    data = json.loads(page.partition(PREVIEW_TAG)[2].partition(b"</script>")[0])
    origin = data.get("origin_mm")
    if not isinstance(origin, list) or len(origin) != 3:
        return None  # Older previews are centred without recording where
    result = {}
    for mesh in data.get("meshes", []):
        points = mesh.get("points")
        if points:
            result[mesh["id"]] = tuple(
                tuple(pick(p[i] for p in points) + origin[i] for i in range(3)) for pick in (min, max)
            )
    return result


def rewire(nets, instance, pins):
    """Replace one instance's endpoints. Everything else keeps its net and position."""
    prefix = instance + "."
    wanted = {}
    for terminal, net in pins:
        wanted.setdefault(net, []).append(prefix + terminal)
    result = {}
    for name, endpoints in nets.items():
        kept = [e for e in endpoints if not e.startswith(prefix)]
        new = wanted.get(name, [])
        old = next((i for i, e in enumerate(endpoints) if e.startswith(prefix)), None)
        if old is None:
            result[name] = kept + new
        else:
            at = sum(not e.startswith(prefix) for e in endpoints[:old])
            result[name] = kept[:at] + new + kept[at:]
    return result


def _record(records, instance):
    for record in (records or {}).get("components", []):
        if instance in record.get("parts", []):
            return record
    return None


def _shown(value):
    return f"{round(value, 2):g}"


def _listed(names):
    names = list(names)
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _size(values):
    return " × ".join(f"{v:g}" for v in values)


def _placement(slot, item):
    try:
        return interfaces.place(slot, item)
    except interfaces.Incompatible:
        return None


def _range(low, high):
    return _shown(low) if low == high else f"{_shown(low)}–{_shown(high)}"


def _source(nets, net, instance):
    """Sources come first on a net. The slot's own endpoints never supply it."""
    return next((e for e in nets.get(net, []) if not e.startswith(instance + ".")), None)


def _voltage(records, endpoint, prop):
    """The source's recorded voltage interval, or why it is unknown."""
    owner = endpoint.split(".", 1)[0]
    record = _record(records, owner)
    raw = (record or {}).get("properties", {}).get(prop)
    if not isinstance(raw, dict):
        return None, f"{endpoint} has no recorded {prop.replace('_', ' ')}"
    kinds = {s.get("id"): s.get("kind") for s in (records or {}).get("sources", [])}
    if kinds.get(raw.get("source")) == "estimate" or raw.get("unit") not in VOLTS:
        return None, f"{endpoint} voltage is estimated or uses an unknown unit"
    scale, spread = VOLTS[raw["unit"]], raw.get("tolerance", 0)
    if "value" in raw:
        return (scale * (raw["value"] - spread), scale * (raw["value"] + spread)), None
    if "min" in raw and "max" in raw:
        return (scale * raw["min"], scale * raw["max"]), None
    return None, f"{endpoint} voltage has no complete range"


def _occupant(base, slot, family):
    record = _record(base.records, slot.id)
    number = (record or {}).get("part_number")
    return next((interfaces.part(r) for r in family if r.get("number") == number), None)


def _frame(base, slot, current):
    """Locate the slot frame in assembly coordinates from the part the base run measured in it."""
    placed = current and _placement(slot, current)
    if base.bounds is None or not placed or slot.id not in base.bounds:
        return None, "The base run has no measured frame for this slot"
    rotation, _ = placed
    size = (*interfaces.footprint(current, rotation), current.size[2])
    low, high = base.bounds[slot.id]
    if any(abs((b - a) - s) > FRAME_TOLERANCE_MM for a, b, s in zip(low, high, size)):
        return None, f"{current.number} measures differently in run {base.run} than in the catalog"
    return tuple(low[i] - (slot.datum[i] - size[i] / 2) for i in (0, 1)) + (low[2],), None


def _gap(a, b):
    return sqrt(sum(max(0.0, b[0][i] - a[1][i], a[0][i] - b[1][i]) ** 2 for i in range(3)))


def propose(base, slot, record, family=(), *, alternatives=True):
    """Evaluate one catalog part in one slot against a base run. Deterministic for equal inputs."""
    item = interfaces.part(record)
    family = list(family)
    current = _occupant(base, slot, family)
    findings = []

    def add(key, status, detail, evidence, requirement=slot.requirement):
        findings.append({"id": key, "status": status, "requirement": requirement, "evidence": evidence,
                         "detail": detail})

    # Geometry
    try:
        rotation, origin = interfaces.place(slot, item)
        placed = True
        add("fit", "pass", f"{item.number} is {_size(item.size)} mm and fits slot {slot.id} "
            f"({_size(slot.volume)} mm) turned {rotation}°.", "catalog STEP bounds")
    except interfaces.Incompatible as exc:
        rotation, origin, placed = None, None, False
        add("fit", "fail", f"{exc}.", "catalog STEP bounds")
    frame, unknown = _frame(base, slot, current)
    for target, minimum, requirement in slot.clearances:
        key = f"separation_{target}"
        if not placed:
            add(key, "unavailable", f"Separation from {target} needs a placement.", "missing", requirement)
        elif frame is None or target not in base.bounds:
            reason = unknown or f"Run {base.run} has no measured bounds for {target}"
            add(key, "unavailable", f"{reason}. The rebuild measures it.", "missing", requirement)
        else:
            size = interfaces.footprint(item, rotation)
            low = tuple(frame[i] + slot.datum[i] - size[i] / 2 for i in (0, 1)) + (frame[2],)
            box = (low, (low[0] + size[0], low[1] + size[1], low[2] + item.size[2]))
            gap = _gap(box, base.bounds[target])
            clear = gap >= minimum - BOUNDS_TOLERANCE_MM
            add(key, "pass" if clear else "fail",
                f"{item.number} and {target} bounding boxes are {_shown(gap)} mm apart (min {_shown(minimum)} mm).",
                "bounding boxes", requirement)
    add("connector_access", "unavailable", f"Connector positions are not recorded for {item.number}.", "missing")
    if not placed:
        add("mounting", "unavailable", "Mounting needs a placement.", "missing")
    else:
        status = interfaces.mounting(slot, item, rotation, origin)
        if status == "unverified":
            add("mounting", "unavailable", "Mounting holes are not recorded. A centred board may still miss them.",
                "missing")
        else:
            add("mounting", "pass" if status == "aligned" else "fail",
                f"Mounting holes are {status} within {interfaces.HOLE_TOLERANCE_MM} mm.", "catalog")

    # Electrical. Supplies and returns get their own checks, so a missing rail fails alone.
    nets = base.nets
    supplies = interfaces.RATINGS.keys()
    problems = []
    for name, role in item.terminals.items():
        if role not in supplies and role not in slot.signals:
            problems.append(f"Slot {slot.id} has no {role} signal for {item.number} {name}")
    for role, net in slot.signals.items():
        if role in supplies:
            continue
        if role not in slot.optional and role not in item.terminals.values():
            problems.append(f"{item.number} has no terminal for {role}, which slot {slot.id} requires")
        if net not in nets:
            problems.append(f"Run {base.run} has no {net} net for {role}")
    pins = tuple((name, slot.signals[role]) for role in slot.signals
                 for name, wanted in item.terminals.items() if wanted == role)
    add("roles", "fail" if problems else "pass",
        ". ".join(problems) + "." if problems else f"{len(pins)} terminals map to project nets by role.", "netlist")

    sources = {}
    for role, rating in ((r, interfaces.RATINGS[r]) for r in supplies if r in item.terminals.values()):
        terminals = [n for n, r in item.terminals.items() if r == role]
        names = _listed(terminals)
        key = "rail_" + role
        net = slot.signals.get(role)
        source = net and _source(nets, net, slot.id)
        if not net or not source:
            where = f"slot {slot.id} provides none" if not net else f"{net} has no source in run {base.run}"
            verb = "needs" if len(terminals) == 1 else "need"
            add(key, "fail", f"{item.number} {names} {verb} a {role.replace('_', ' ')} rail, but {where}.", "netlist")
            continue
        sources[role] = source.split(".", 1)[0]
        limits = next(((low, high) for r, low, high in item.ratings if r == role), None)
        span, reason = _voltage(base.records, source, SUPPLY_PROPERTY[role])
        if limits is None or span is None:
            reason = reason or f"{item.number} has no recorded {rating} range"
            add(key, "unavailable", f"{net} from {source}: {reason}.", "missing")
            continue
        inside = limits[0] <= span[0] and span[1] <= limits[1]
        add(key, "pass" if inside else "fail", f"{net} from {source} is {_range(*span)} V. "
            f"{item.number} {names} {'accepts' if len(terminals) == 1 else 'accept'} {_range(*limits)} V.",
            "records")

    ground = slot.signals.get(RETURN)
    if RETURN not in item.terminals.values() or not ground or not sources:
        add("shared_return", "unavailable", "No supplied rail to compare with the return.", "missing")
    else:
        owners = sorted(set(sources.values()))
        missing = [o for o in owners if not any(e.startswith(o + ".") for e in nets.get(ground, []))]
        add("shared_return", "fail" if missing else "pass",
            f"{ground} does not reach {_listed(missing)}, which {'supplies' if len(missing) == 1 else 'supply'} "
            f"{item.number}." if missing else f"{ground} joins {item.number} to {_listed(owners)}.", "netlist")

    if item.control is None or slot.controls is None:
        add("control", "unavailable", "The control scheme is not recorded for both sides.", "missing")
    else:
        fits = item.control in slot.controls
        add("control", "pass" if fits else "fail",
            f"{item.number} uses {item.control.replace('_', '/')} control. Slot {slot.id} drives "
            f"{' or '.join(c.replace('_', '/') for c in slot.controls)}.", "catalog")

    resolved = rewire(nets, slot.id, pins)
    seen, clashes = {}, []
    for net, endpoints in resolved.items():
        for endpoint in endpoints:
            if endpoint in seen:
                clashes.append(f"{endpoint} is on {seen[endpoint]} and {net}")
            seen.setdefault(endpoint, net)
    # Each control input needs its own controller output. Shared or doubled outputs conflict.
    inputs = [(name, net) for name, net in pins if CONTROL.search(item.terminals[name])]
    shared = {}
    for name, net in inputs:
        shared.setdefault(net, []).append(name)
    for net, names in shared.items():
        others = [e for e in resolved.get(net, []) if not e.startswith(slot.id + ".")]
        if len(names) > 1:
            clashes.append(f"{' and '.join(names)} share {net}")
        if len(others) != 1:
            clashes.append(f"{net} has {len(others)} controller outputs, not one")
    drivers = [_source(resolved, net, slot.id) for net in shared]
    add("exclusive_gpio", "fail" if clashes else "pass", ". ".join(clashes) + "." if clashes
        else f"{len(drivers)} control inputs each have their own output: {', '.join(drivers)}.", "netlist")

    changed = sorted(net for net in nets if nets[net] != resolved[net])
    moved = current is None or not placed or _placement(slot, current) != (rotation, origin)
    aspects = [k for k, flag in (("placement", moved), ("part", current is None or current.number != item.number),
                                 ("wiring", bool(changed))) if flag]
    blocked = any(f["status"] == "fail" for f in findings)
    result = {
        "format_version": 1,
        "base": base.candidate,
        "slot": slot.id,
        "from": current.number if current else None,
        "to": item.number,
        "status": "blocked" if blocked else "ready",
        "first": next((f for f in findings if f["status"] == "fail"), None),
        "transform": placed and {"frame": slot.frame, "rotation_deg": rotation, "origin_mm": list(origin)} or None,
        "pins": [[name, net, _source(resolved, net, slot.id)] for name, net in pins],
        "changes": [{"net": net, "before": [e for e in nets[net] if e.startswith(slot.id + ".")],
                     "after": [e for e in resolved[net] if e.startswith(slot.id + ".")]} for net in changed],
        "unchanged": len(nets) - len(changed),
        "nets": resolved,
        "outputs": sorted({f for a in aspects for f in OUTPUTS[a] if f in base.files}),
        "findings": findings,
        "alternative": None,
    }
    if blocked and alternatives:
        exclude = {item.number, current.number if current else None}
        result["alternative"] = next((r["number"] for r in family if r["number"] not in exclude and propose(
            base, slot, r, family, alternatives=False)["status"] == "ready"), None)
    return result


def _scalar(record, key):
    raw = (record or {}).get("properties", {}).get(key)
    return raw.get("value") if isinstance(raw, dict) and isinstance(raw.get("value"), (int, float, list)) else None


def _wheel_rpm(plan):
    """The fastest average wheel speed the plan's commands ask for, or None when they cannot be read."""
    motion = plan.get("motion") or {}
    params = plan.get("parameters") or {}
    scales = {}
    for actuator in motion.get("actuators") or []:
        scale = actuator.get("counts_per_rev")
        if isinstance(scale, str) and scale.startswith("$"):
            scale = params.get(scale[1:])
        if not isinstance(scale, (int, float)) or scale <= 0:
            return None
        scales[actuator["id"]] = scale
    speeds = [abs(counts) / scales[name] / command["duration_s"] * 60
              for command in motion.get("commands") or [] if command.get("duration_s", 0) > 0
              for name, counts in (command.get("counts") or {}).items() if name in scales]
    return max(speeds) if speeds else None


def motor_pair(base, record, family=(), *, driver="driver", alternatives=True):
    """Check a catalog gearmotor for every motor the base run drives, before anything is rebuilt.

    The motors share one component record. The housing is compared with the motor it replaces, the electrical
    limits with the driver record of the base run, and speed with the commands the plan keeps. Loads and the
    trajectory come only from the rebuild. Deterministic for equal inputs.
    """
    plan = base.plan
    actuated = [a.get("part") for a in (plan.get("motion") or {}).get("actuators") or []]
    current = _record(base.records, actuated[0]) if actuated else None
    if current is not None and not set(actuated) <= set(current.get("parts", [])):
        current = None  # Not a matched pair in one record
    board = _record(base.records, driver)
    number, before = record["part_number"], (current or {}).get("part_number")
    findings = []

    def add(key, status, detail, evidence, requirement="R2"):
        findings.append({"id": key, "status": status, "requirement": requirement, "evidence": evidence,
                         "detail": detail})

    old = _scalar(current, "size")
    new = record["step_mm"]
    if not isinstance(old, list) or len(old) != 3:
        add("fit", "unavailable", f"Run {base.run} records no size for the motors. The rebuild measures it.",
            "missing")
    elif sorted(new) == sorted(old):
        add("fit", "pass", f"{number} uses the same {_size(new)} mm housing as the {before}.", "catalog STEP bounds")
    elif all(a <= b + BOUNDS_TOLERANCE_MM for a, b in zip(sorted(new), sorted(old))):
        add("fit", "pass", f"{number} is {_size(new)} mm, within the {before}'s {_size(old)} mm.",
            "catalog STEP bounds")
    else:
        add("fit", "unavailable", f"{number} is {_size(new)} mm, larger than the {before}'s {_size(old)} mm. "
            "The rebuild checks interference.", "catalog STEP bounds")

    stall, limit = record.get("stall_a_estimate"), _scalar(board, "continuous_current")
    if stall is None or limit is None:
        add("channel_current", "unavailable", "The stall current or the driver's channel rating is not recorded.",
            "missing")
    else:
        add("channel_current", "pass" if 0 < stall <= limit else "fail",
            f"Estimated stall {_shown(stall)} A per motor vs {_shown(limit)} A per channel of the "
            f"{(board or {}).get('part_number')}.", "records")

    rated, kept = record.get("nominal_v"), _scalar(current, "voltage")
    span = (board or {}).get("properties", {}).get("voltage") or {}
    low, high = span.get("min"), span.get("max")
    if rated is None or low is None or high is None:
        add("motor_voltage", "unavailable", "The motor rating or the driver supply range is not recorded.",
            "missing")
    elif not low <= rated <= high:
        add("motor_voltage", "fail", f"{number} is rated {_shown(rated)} V. The {board.get('part_number')} "
            f"supplies {_range(low, high)} V.", "records")
    elif rated != kept:
        add("motor_voltage", "unavailable", f"{number} is rated {_shown(rated)} V, not {_shown(kept)} V like the "
            f"{before}. The rebuild checks the motor supply.", "records")
    else:
        add("motor_voltage", "pass", f"{number} is rated {_shown(rated)} V like the {before}, within the "
            f"{board.get('part_number')}'s {_range(low, high)} V.", "records")

    needed, top = _wheel_rpm(plan), record.get("no_load_rpm")
    if needed is None or top is None:
        add("speed", "unavailable", "The commanded wheel speed cannot be read from the plan.", "missing", "R4")
    else:
        add("speed", "pass" if needed <= top else "fail",
            f"The commands turn each wheel at up to {_shown(needed)} rpm on average. {number} turns at most "
            f"{_shown(top)} rpm unloaded.", "plan commands", "R4")
    add("loads", "unavailable", "Wheel loads, the simulated path and energy come from the rebuild.", "missing",
        "R4")

    scale = record["gear_ratio"] * record["encoder_counts_motor_rev"]
    blocked = any(f["status"] == "fail" for f in findings)
    outputs = OUTPUTS["part"] + ("electrical.json", "energy.csv", "energy.json", "energy.svg", "review.md",
                                 "simulation.json", "trace.csv", "trajectory.svg")
    result = {
        "format_version": 1,
        "base": base.candidate,
        "part": "motor",
        "instances": actuated,
        "from": before,
        "to": number,
        "status": "blocked" if blocked else "ready",
        "first": next((f for f in findings if f["status"] == "fail"), None),
        "scale": {"before": _counts(plan), "after": round(scale, 4)},
        "changes": [],  # Same terminals: every net keeps its endpoints
        "outputs": sorted(f for f in set(outputs) if f in base.files and before != number),
        "findings": findings,
        "alternative": None,
    }
    if blocked and alternatives:
        result["alternative"] = next((r["part_number"] for r in family if r["part_number"] not in {number, before}
                                      and motor_pair(base, r, family, driver=driver, alternatives=False)["status"]
                                      == "ready"), None)
    return result


def _counts(plan):
    """Encoder counts per wheel turn in the base plan."""
    value = (plan.get("parameters") or {}).get("counts_per_rev")
    return value if isinstance(value, (int, float)) else None
