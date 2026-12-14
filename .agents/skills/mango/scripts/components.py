"""Component records: what each part is, the evidence behind its numbers and who verified it.

components.json sits next to plan.json. Only a human can verify proposed records. It
links plan parts to purchased, printed, consumable and tool records, and lists what the CAD
leaves out, such as fasteners, wire, adhesive, shims and tools. A build compares the records
with the plan and the exported solids. A contradiction fails the build. A value without
evidence stays unknown and keeps its record open for review.
"""

import re
from datetime import date

if __package__ == "mango":
    from . import skill_module

    _plan = skill_module("plan")
    format_version, identifier, motion = _plan.format_version, _plan.identifier, _plan.motion
    number, require, text = _plan.number, _plan.require, _plan.text
else:
    from plan import format_version, identifier, motion, number, require, text

FORMAT = 1
NAME = "components.json"
KINDS = ("purchased", "printed", "consumable", "tool")
FIT = 0.01  # mm. Records and solids agree to within measurement noise.

# Units of each dimension with their factor to the first, which Mango compares in.
UNITS = {
    "length": {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4},
    "mass": {"g": 1.0, "kg": 1000.0},
    "voltage": {"V": 1.0, "mV": 0.001},
    "current": {"A": 1.0, "mA": 0.001},
    "charge": {"mAh": 1.0, "Ah": 1000.0},
    "speed": {"rpm": 1.0},
    "torque": {"N mm": 1.0, "N m": 1000.0, "kgf cm": 98.0665},
    "power": {"W": 1.0, "mW": 0.001},
    "count": {"count": 1.0},
    "ratio": {"": 1.0},
}
PROPERTIES = {
    "size": "length",  # [x, y, z] of the envelope, in any order
    "diameter": "length",
    "width": "length",
    "length": "length",
    "shaft_diameter": "length",
    "mass": "mass",
    "voltage": "voltage",
    "logic_voltage": "voltage",
    "no_load_current": "current",
    "rated_current": "current",
    "stall_current": "current",
    "continuous_current": "current",
    "peak_current": "current",
    "capacity": "charge",
    "no_load_speed": "speed",
    "rated_speed": "speed",
    "rated_torque": "torque",
    "stall_torque": "torque",
    "power": "power",
    "counts_per_rev": "count",
    "gear_ratio": "ratio",
}
RECORD_FIELDS = {
    "id", "name", "kind", "parts", "quantity", "part_number", "revision", "status", "verified",
    "properties", "mounting", "pins", "notes",
}  # fmt: skip
TEXT_FIELDS = ("part_number", "revision", "mounting", "notes")
# Required and optional fields of each kind of source.
SOURCES = {
    "datasheet": ({"id", "kind", "date", "url", "rights"}, {"note"}),
    "measurement": ({"id", "kind", "date", "method"}, {"rights", "note"}),
    "estimate": ({"id", "kind", "date", "note"}, set()),
}
VALUE_FIELDS = {"value", "min", "max", "unit", "tolerance", "source"}


def fields(item, allowed, required, where):
    require(isinstance(item, dict), f"Expected an object at {where}")
    unknown = sorted(set(item) - allowed)
    require(not unknown, f"{where} has unknown fields {', '.join(unknown)}")
    missing = sorted(required - set(item))
    require(not missing, f"{where} needs {', '.join(missing)}")


def day(value, where):
    require(isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value), f"{where} needs YYYY-MM-DD")
    try:
        date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{where} is not a calendar date: {value}") from None


def unique(items, kind, where):
    require(isinstance(items, list), f"{where} must be a list")
    seen = set()
    for i, item in enumerate(items):
        key = item.get("id") if isinstance(item, dict) else None
        require(identifier(key), f"Use letters, digits, _ or - for {where}[{i}].id")
        require(key.casefold() not in seen, f"Duplicate {kind} id: {key}")
        seen.add(key.casefold())
    return items


def magnitude(value, where):
    require(number(value), f"{where} needs a finite number")
    return float(value)


def read_sources(data):
    found = {}
    for source in unique(data.get("sources", []), "source", "sources"):
        where = f"Source {source['id']}"
        kind = source.get("kind")
        require(kind in SOURCES, f"{where} kind must be one of {', '.join(SOURCES)}")
        required, optional = SOURCES[kind]
        fields(source, required | optional, required, where)
        day(source["date"], f"{where} date")
        for field in (required | optional) - {"id", "kind", "date"}:
            require(field not in source or text(source[field]), f"{where} needs text in {field}")
        if kind == "datasheet":
            require(re.fullmatch(r"https?://\S+", source["url"]), f"{where} url must start with https://")
        found[source["id"]] = source
    return found


def resolve(name, raw, known, where):
    """Convert one property to Mango's units. None stays None: a value nobody has evidence for."""
    if raw is None:
        return None
    dimension = PROPERTIES[name]
    fields(raw, VALUE_FIELDS, {"source"}, where)
    units = UNITS[dimension]
    unit = raw.get("unit", "" if dimension == "ratio" else None)
    require(unit is not None, f"{where} needs a unit: {' or '.join(units)}")
    if unit not in units:
        other = next((d for d, table in UNITS.items() if unit in table), None)
        hint = f". {unit} measures {other}" if other else ""
        raise ValueError(f"{where} is a {dimension}. Use {' or '.join(units)}, not {unit!r}{hint}")
    factor = units[unit]
    require(raw["source"] in known, f"{where} cites unknown source {raw['source']!r}")
    resolved = {
        "unit": unit,
        "source": raw["source"],
        "evidence": known[raw["source"]]["kind"],
        "tolerance": 0.0,
    }
    if "tolerance" in raw:
        tolerance = magnitude(raw["tolerance"], f"{where}.tolerance")
        require(tolerance >= 0, f"{where}.tolerance cannot be negative")
        resolved["tolerance"] = tolerance * factor
    if "value" in raw:
        require("min" not in raw and "max" not in raw, f"{where} takes value, or min and max")
        value = raw["value"]
        if name == "size":
            require(isinstance(value, list) and len(value) == 3, f"{where} needs three lengths")
            value = tuple(magnitude(v, f"{where}[{i}]") * factor for i, v in enumerate(value))
            require(min(value) > 0, f"{where} needs positive lengths")
        else:
            value = magnitude(value, where) * factor
            require(value >= 0, f"{where} cannot be negative")
        resolved["value"] = value
        return resolved
    require(name != "size", f"{where} needs three lengths in value")
    require("min" in raw or "max" in raw, f"{where} needs value, or min and max")
    low = magnitude(raw["min"], f"{where}.min") * factor if "min" in raw else None
    high = magnitude(raw["max"], f"{where}.max") * factor if "max" in raw else None
    if low is not None and high is not None:
        require(low <= high, f"{where} has min {raw['min']:g} above max {raw['max']:g}. Swap them")
    resolved.update(min=low, max=high)
    return resolved


def count(record, linked):
    """Parts in the CAD count themselves. Anything else states a quantity, or is used as needed."""
    key, kind = record["id"], record["kind"]
    if linked:
        require("quantity" not in record, f"Component {key} counts its plan parts. Remove quantity")
        return len(linked)
    amount = record.get("quantity", 1 if kind == "tool" else None)
    if isinstance(amount, dict):
        where = f"Component {key}.quantity"
        require(kind == "consumable", f"{where} must be a whole number for a {kind} item")
        fields(amount, {"value", "unit"}, {"value", "unit"}, where)
        require(magnitude(amount["value"], where) > 0, f"{where} must be positive")
        units = {**UNITS["length"], **UNITS["mass"]}
        require(amount["unit"] in units, f"{where} unit must be one of {', '.join(units)}")
        return amount
    if amount is None:
        require(kind != "purchased", f"Component {key} needs plan parts or a whole quantity")
        return None
    require(type(amount) is int and amount > 0, f"Component {key} needs a positive whole quantity")
    return amount


def verification(record):
    key, kind = record["id"], record["kind"]
    if kind != "purchased":
        require(
            "status" not in record and "verified" not in record,
            f"Only purchased components are verified. {key} is {kind}",
        )
        return None
    status = record.get("status", "proposed")
    require(status in ("proposed", "verified"), f"Component {key} status must be proposed or verified")
    if status == "proposed":
        require("verified" not in record, f"Component {key} is proposed but has verified details")
        return status
    where = f"Component {key}.verified"
    fields(record.get("verified"), {"by", "date"}, {"by", "date"}, where)
    require(text(record["verified"]["by"]), f"{where}.by needs the reviewer's name")
    day(record["verified"]["date"], f"{where}.date")
    require(text(record.get("part_number")), f"Component {key} is verified, so it needs a part_number")
    return status


def validate(data, plan):
    """Check components.json against the plan. Returns the records with values in Mango's units."""
    format_version(data, NAME, FORMAT)
    readable = isinstance(data, dict) and data.get("format_version") == FORMAT
    require(readable, f"{NAME} needs format_version {FORMAT}")
    unknown = sorted(set(data) - {"format_version", "sources", "components"})
    require(not unknown, f"{NAME} has unknown fields {', '.join(unknown)}")
    known = read_sources(data)
    printed = {part["id"]: "print_rotation_deg" in part for part in plan["parts"]}
    owner, result = {}, []
    records = unique(data.get("components"), "component", "components")
    require(records, f"{NAME} needs at least one component")
    for record in records:
        key = record["id"]
        fields(record, RECORD_FIELDS, {"id", "name", "kind"}, f"Component {key}")
        require(text(record["name"]), f"Component {key} needs a name")
        kind = record["kind"]
        require(kind in KINDS, f"Component {key} kind must be one of {', '.join(KINDS)}")
        for field in TEXT_FIELDS:
            value = record.get(field)
            require(value is None or text(value), f"Component {key} needs text or null in {field}")

        linked = record.get("parts", [])
        require(isinstance(linked, list), f"Component {key} parts must be a list of plan part IDs")
        for part in linked:
            require(part in printed, f"Component {key} lists {part!r}, which plan.json does not have")
            require(part not in owner, f"Part {part} belongs to both {owner.get(part)} and {key}")
            owner[part] = key
            if kind == "printed":
                unprinted = f"Component {key} is printed, but plan part {part} has no print_rotation_deg"
                require(printed[part], unprinted)
            else:
                require(not printed[part], f"Plan part {part} is printed, but component {key} is {kind}")

        properties = record.get("properties", {})
        require(isinstance(properties, dict), f"Component {key} properties must be an object")
        values = {}
        for name, raw in properties.items():
            known_names = ", ".join(PROPERTIES)
            require(name in PROPERTIES, f"Component {key} has unknown property {name!r}. Use {known_names}")
            values[name] = resolve(name, raw, known, f"Component {key} {name}")

        pins = unique(record.get("pins", []), f"{key} pin", f"Component {key} pins")
        for pin in pins:
            fields(pin, {"id", "function"}, {"id", "function"}, f"Component {key} pin {pin['id']}")
            require(text(pin["function"]), f"Component {key} pin {pin['id']} needs a function")

        result.append(
            {
                **{field: record[field] for field in ("id", "name", "kind")},
                **{field: record.get(field) for field in TEXT_FIELDS},
                "parts": linked,
                "quantity": count(record, linked),
                "status": verification(record),
                "verified": record.get("verified"),
                "properties": values,
                "pins": pins,
            }
        )
    return {"sources": known, "components": result, "owner": owner}


# ---- Checks against the plan and the exported solids ------------------------------------------


def envelope(values):
    """The record's bounding box, smallest side first, and its uncertainty. None if unknown."""
    size = values.get("size")
    if size and "value" in size:
        return tuple(sorted(size["value"])), size["tolerance"]
    across, along = values.get("diameter"), values.get("width") or values.get("length")
    if across and along and "value" in across and "value" in along:
        sides = sorted((across["value"], across["value"], along["value"]))
        return tuple(sides), max(across["tolerance"], along["tolerance"])
    return None


def fit(sides, solid):
    """The smallest spare room between the record and the modeled solid, sides sorted alike."""
    modeled = sorted(solid.bounding_box().size)
    return min((m - s, s, m) for s, m in zip(sides, modeled))


def check(record, spec, parts):
    """One row: fail on a contradiction, pass when settled by evidence, otherwise open."""
    values, linked = record["properties"], record["parts"]
    wrong, doubts, margins = [], [], []
    unknown = [name for name, value in values.items() if value is None]

    def missing(name):
        if name not in unknown:
            unknown.append(name)

    shape = envelope(values)
    if shape:
        sides, tolerance = shape
        spread = f" ± {tolerance:g}" if tolerance else ""
        for part in linked:
            margin, side, modeled = fit(sides, parts[part])
            margins.append(margin)
            if margin + tolerance < -FIT:
                wrong.append(
                    f"{part} is modeled {modeled:.3f} mm where the part measures {side:g}{spread} mm. "
                    "Enlarge the envelope or choose a smaller part"
                )
            elif margin - tolerance < -FIT:
                doubts.append(f"{part} may be too small: {modeled:.3f} mm modeled for {side:g}{spread} mm.")
    elif record["kind"] != "printed":
        missing("size")

    drive = spec["drive"]
    if drive and {spec["joints"][drive[s]]["child"] for s in ("left", "right")} & set(linked):
        diameter = values.get("diameter")
        if not (diameter and "value" in diameter):
            missing("diameter")
        elif abs(diameter["value"] - drive["wheel_diameter"]) > diameter["tolerance"] + FIT:
            wrong.append(
                f"its diameter {diameter['value']:g} mm differs from the drive's wheel_diameter "
                f"{drive['wheel_diameter']:g} mm. Update wheel_diameter and the wheels, then the commands"
            )
    declared = {}
    for key, actuator in spec["actuators"].items():
        if actuator["part"] in linked:
            declared.setdefault(actuator["counts_per_rev"], []).append(key)
    if declared:
        given = values.get("counts_per_rev")
        if not (given and "value" in given):
            missing("counts_per_rev")
        for counts, actuators in declared.items():
            if given and "value" in given and abs(given["value"] - counts) > given["tolerance"]:
                wrong.append(
                    f"it gives {given['value']:g} counts per revolution where {' and '.join(actuators)} "
                    f"declare {counts:g}. Update counts_per_rev, then the commands"
                )

    head = record["id"] if linked == [record["id"]] else f"{record['id']} on {' and '.join(linked)}"
    row = {"id": f"component_{record['id']}"}
    if margins:
        row.update(value=round(min(margins), 6), unit="mm")
    if wrong:
        return {**row, "status": "fail", "detail": f"{head}: " + "; ".join(wrong) + "."}

    estimated = [name for name, value in values.items() if value and value["evidence"] == "estimate"]
    notes = []
    if record["kind"] == "purchased" and record["status"] == "verified":
        revision = f"revision {record['revision']}" if record.get("revision") else "revision unknown"
        notes.append(f"Verified on {record['verified']['date']}: {record['part_number']}, {revision}.")
    elif record["kind"] == "purchased":
        notes.append("Proposed, not verified." + ("" if record.get("part_number") else " No part number."))
    elif record["kind"] == "printed":
        notes.append("Printed from the model.")
    if margins:
        notes.append(f"Fits with {min(margins):.3f} mm to spare.")
    notes.extend(doubts)
    if estimated:
        notes.append(f"Estimated: {', '.join(estimated)}.")
    if unknown:
        notes.append(f"Unknown: {', '.join(unknown)}.")
    settled = not (doubts or estimated or unknown)
    if record["kind"] == "purchased":
        settled = settled and record["status"] == "verified"
    return {**row, "status": "pass" if settled else "manual", "detail": f"{head}. " + " ".join(notes)}


def checks(records, plan, parts):
    """A row for each record placed in the CAD, then one for the plan parts without a record."""
    spec = motion(plan) or {"joints": {}, "actuators": {}, "drive": None}
    rows = [check(record, spec, parts) for record in records["components"] if record["parts"]]
    kinds = [record["kind"] for record in records["components"]]
    tally = ", ".join(f"{kinds.count(kind)} {kind}" for kind in KINDS if kind in kinds)
    verified = sum(record["status"] == "verified" for record in records["components"])
    detail = f"{len(kinds)} records: {tally}. {verified} of {kinds.count('purchased')} purchased verified."
    missing = [part["id"] for part in plan["parts"] if part["id"] not in records["owner"]]
    if missing:
        detail += f" No record for {', '.join(missing)}."
    else:
        detail += " Every plan part has a record."
    rows.append({"id": "components", "status": "manual" if missing else "pass", "detail": detail})
    return rows


# ---- Review ---------------------------------------------------------------------------------


def amount(record):
    quantity = record["quantity"]
    if quantity is None:
        return "as needed"
    if isinstance(quantity, dict):
        return f"{quantity['value']:g} {quantity['unit']}"
    return str(quantity)


def shown(name, value):
    """A property in the units it was recorded in, with its source."""
    if value is None:
        return f"{name} unknown"
    factor = UNITS[PROPERTIES[name]][value["unit"]]
    unit = {"": "", "count": " counts"}.get(value["unit"], f" {value['unit']}")
    if "value" not in value:
        low = "" if value["min"] is None else f"{value['min'] / factor:g}"
        high = "" if value["max"] is None else f"{value['max'] / factor:g}"
        span = f"{low} to {high}" if low and high else (f"at least {low}" if low else f"at most {high}")
        return f"{name} {span}{unit} [{value['source']}]"
    raw = value["value"]
    figures = " × ".join(f"{v / factor:g}" for v in raw) if isinstance(raw, tuple) else f"{raw / factor:g}"
    spread = f" ± {value['tolerance'] / factor:g}" if value["tolerance"] else ""
    return f"{name} {figures}{spread}{unit} [{value['source']}]"


def summary(records):
    """Markdown lines for review.md: every record, its facts and the sources they cite."""
    lines = [
        "| Component | Kind | Quantity | Part number | Status | Plan parts |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for record in records["components"]:
        status = record["status"] or "n/a"
        if status == "verified":
            status = f"verified {record['verified']['date']}"
        part_number = record.get("part_number") or ("unknown" if record["kind"] == "purchased" else "")
        lines.append(
            f"| {record['id']} · {record['name']} | {record['kind']} | {amount(record)} | {part_number} "
            f"| {status} | {', '.join(record['parts']) or 'not in CAD'} |"
        )
    for record in records["components"]:
        facts = [shown(name, value) for name, value in record["properties"].items()]
        if record.get("mounting"):
            facts.append(f"mounting: {record['mounting']}")
        if record["pins"]:
            facts.append("pins " + ", ".join(f"{pin['id']} ({pin['function']})" for pin in record["pins"]))
        sentences = ["; ".join(facts)] if facts else []
        if record.get("notes"):
            sentences.append(record["notes"].rstrip("."))
        if sentences:
            lines.extend(["", f"**{record['id']}**: " + ". ".join(sentences) + "."])
    if records["sources"]:
        lines.extend(["", "Sources:", ""])
        for key, source in records["sources"].items():
            where = source.get("url") or source.get("method") or source.get("note")
            rights = f" Rights: {source['rights']}." if source.get("rights") else ""
            lines.append(f"- {key} · {source['kind']}, {source['date']}: {where}{rights}")
    return lines


def quantity_rows(records):
    """One row per component record, including supplies with no geometric instance."""
    yield ("id", "name", "kind", "quantity", "unit", "part_number", "revision", "status", "instances")
    for record in records["components"]:
        quantity = record["quantity"]
        if isinstance(quantity, dict):
            value, unit = quantity["value"], quantity["unit"]
        else:
            value, unit = (quantity, "each") if quantity is not None else ("", "as needed")
        yield (
            record["id"], record["name"], record["kind"], value, unit,
            record.get("part_number"), record.get("revision"), record["status"],
            " ".join(record["parts"]),
        )
