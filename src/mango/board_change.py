"""Local driver changes for reviewed, recipe-based projects with managed wiring."""

from copy import deepcopy

from . import circuit, drive, geometry, interfaces, proposal, publication, runner
from . import project_store as store
from .design_contract import criteria
from .jobs import Conflict


def envelope(recipe, plan, slot, current):
    """Support one unmodified rectangular carrier. Never discard custom machining."""
    steps = recipe[slot.id]["steps"]
    if len(steps) != 1 or steps[0]["shape"] != "box":
        raise ValueError("A custom board model needs a design revision")
    box = geometry._step(steps[0], plan["parameters"])
    rotation, _ = interfaces.place(slot, current)
    if (box["corner_radius"] or box["op"] != "add" or box["rotate"][:2] != [0, 0]
            or box["rotate"][2] % 360 != rotation
            or any(abs(x - y) > 0.001 for x, y in zip(box["size"], current.size))):
        raise ValueError("Board geometry differs from its catalog envelope")
    return box


def occupant(records, slot):
    row = next((r for r in records["components"] if slot.id in r.get("parts", [])), None)
    if not row or row["parts"] != [slot.id] or row.get("verified"):
        raise ValueError("The board needs its own proposed component record")
    return row


def choices(project, state):
    """Cheap discovery only. Admission checks the full candidate under the writer lock."""
    if state.get("phase") != "done" or not state.get("circuit_files"):
        return {}
    if not store.editable(project, state):
        return {}
    source = store.design(project)
    group = circuit.read(project, state["circuit_files"])
    slots = interfaces.bind(interfaces.slots(group["interfaces"]), source["plan"])
    result = {}
    for slot in slots.values():
        try:
            row = occupant(group["components"], slot)
            board = drive.driver(row["part_number"])
            envelope(source["geometry"], source["plan"], slot, interfaces.part(board))
        except (ValueError, KeyError):
            continue
        result[slot.id] = board["number"]
    return result


def catalog_values(records, row, board):
    """Keep measured dimensions separate from datasheet ratings, even after another swap."""
    key = "pololu_" + board["number"]
    date = drive.catalog(board=board["number"])["source_date"]
    sources = records.setdefault("sources", [])
    for source in (
        {"id": key, "kind": "datasheet", "date": date, "url": board["specs"],
         "rights": "Manufacturer specifications, linked only"},
        {"id": key + "_cad", "kind": "measurement", "date": date,
         "method": f"STEP bounds from {board['cad']} SHA256 {board['step_sha256']}"},
    ):
        existing = next((s for s in sources if s["id"] == source["id"]), None)
        if existing is None:
            sources.append(source)
        elif existing != source:
            raise ValueError("Catalog evidence conflicts with a project source")
    low, high = board["supply_v"]
    row["properties"] = {
        "size": {"value": board["step_mm"], "unit": "mm", "source": key + "_cad"},
        "mass": {"value": board["mass_g"], "unit": "g", "source": key},
        "voltage": {"min": low, "max": high, "unit": "V", "source": key},
        "continuous_current": {"value": board["continuous_a_per_channel"], "unit": "A", "source": key},
        "peak_current": {"value": board["peak_a_per_channel"], "unit": "A", "source": key},
    }


def replacement(base, recipe, slot, number):
    """Return the check and the exact inputs it authorizes, without changing the base."""
    board = drive.driver(number)
    current = occupant(base.records, slot)
    if current["part_number"] == number:
        raise ValueError("Choose a different board")
    old = interfaces.part(drive.driver(current["part_number"]))
    box = envelope(recipe, base.plan, slot, old)
    check = proposal.propose(base, slot, board, drive.drivers())
    if check["first"]:
        return check, None
    try:
        # Both footprints are centered on the same slot datum. Carry its assembly
        # offset through unchanged, and keep the lower face on the mounting plane.
        if any(old.number in r["text"] for r in base.plan["requirements"]):
            raise ValueError("This board is named in the requirements. Revise the requirement first.")
        if not base.bounds or slot.id not in base.bounds:
            raise ValueError("Board placement could not be measured")
        low, high = base.bounds[slot.id]
        rotation, _ = interfaces.place(slot, old)
        measured = (*interfaces.footprint(old, rotation), old.size[2])
        for i, length in enumerate(measured):
            if (abs(high[i] - low[i] - length) > 0.001
                    or abs((high[i] + low[i]) / 2 - box["at"][i]) > 0.001):
                raise ValueError("Board placement differs from the reviewed model")
        if any(f["id"].startswith("separation_") and f["status"] != "pass" for f in check["findings"]):
            raise ValueError("Board clearance could not be measured")
        item = interfaces.part(board)
        updated = deepcopy(recipe)
        step = updated[slot.id]["steps"][0]
        bottom = box["at"][2] - old.size[2] / 2
        step.update(size=list(item.size), at=[*box["at"][:2], round(bottom + item.size[2] / 2, 8)])
        angle = check["transform"]["rotation_deg"]
        if angle or "rotate" in step:
            step["rotate"] = [0, 0, angle]
        records = deepcopy(base.records)
        row = occupant(records, slot)
        # Old part-specific evidence must not follow the new SKU.
        for field in row.keys() - {"id", "name", "kind", "parts", "part_number", "pins"}:
            del row[field]
        row.update(name=board["name"], part_number=number,
                   pins=[{"id": pin, "function": net} for pin, net, _ in check["pins"]])
        catalog_values(records, row, board)
        group = {"interfaces": base.declaration, "components": records,
                 "netlist": {"format_version": 1, "profile": "project-v1", "nets": check["nets"]}}
        circuit.validate(group, base.plan)
        return check, (updated, group)
    except ValueError as exc:
        finding = {"id": "binding", "status": "fail", "requirement": slot.requirement,
                   "detail": str(exc), "evidence": "project"}
        check["findings"].append(finding)
        check.update(first=finding, status="blocked")
        return check, None


def preview(project, candidate, part, number):
    base = proposal.load(project, candidate)
    if not base.slots or part not in base.slots or not base.recipe:
        raise ValueError("No editable driver in this run")
    return replacement(base, base.recipe, base.slots[part], number)


def prepare(project, command):
    state = store.session(project)
    if (state.get("phase") != "done" or not state.get("circuit_files")
            or not store.editable(project, state) or runner.snapshot(project).candidate != command.base):
        raise Conflict("Refresh the design before changing a board")
    try:
        before = publication.digests(project)
        circuit.read(project, state["circuit_files"])
        payload = store.design(project)
        if command.operation == "undo":
            change = state.get("board_change")
            if not change or change["operation"] != "swap" or state.get("attempt") != command.target:
                raise ValueError("Only the latest board change can be undone")
            old = proposal.load(project, change["base"], measure=False)
            if (not old.recipe or not old.slots or change["part"] not in old.slots
                    or criteria(old.plan) != criteria(payload["plan"])):
                raise ValueError("The original design is unavailable")
            part, number, prior = change["part"], change["from"], change["to"]
            payload["plan"] = old.plan
            payload["geometry"] = old.recipe
            payload["circuit"] = {"interfaces": old.declaration, "components": old.records,
                                  "netlist": {"format_version": 1, "profile": "project-v1", "nets": old.nets}}
        else:
            part, number = command.part, command.prompt
            check, updated = preview(project, command.base, part, number)
            if not updated:
                raise ValueError(check["first"]["detail"])
            prior = check["from"]
            model = next(p for p in payload["plan"]["parts"] if p["id"] == part)
            old_chip = drive.driver(prior)["name"].split()[-1]
            if prior in model["name"] or old_chip in model["name"]:
                model["name"] = drive.driver(number)["name"]
            payload["geometry"], payload["circuit"] = updated
        circuit.validate(payload["circuit"], payload["plan"])
        geometry.validate(payload["geometry"], payload["plan"]["parameters"], {p["id"] for p in payload["plan"]["parts"]})
    except (KeyError, TypeError, OSError, ValueError) as exc:
        raise Conflict("The board cannot be changed on this design") from exc
    label = "Restore" if command.operation == "undo" else "Change to"
    turn = f"{part} · {label} Pololu {number}"
    state.pop("corrects", None)
    return {**state, "kind": "revision", "phase": "publish", "response": payload, "before": before,
            "focus": part, "issue": "", "attempts_left": 0, "criteria": criteria(payload["plan"]),
            "turns": [*state.get("turns", []), turn], "replies": state.get("replies", {}),
            "board_change": {"part": part, "operation": command.operation, "base": command.base,
                             "from": prior, "to": number}}
