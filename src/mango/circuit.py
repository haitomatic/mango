"""Optional generated wiring. Files without an ownership digest stay human-managed."""

import hashlib
import json

from . import drive, interfaces, skill_module

FILES = {"interfaces": "extras/interfaces.json", "components": "components.json", "netlist": "extras/netlist.json"}


def validate(group, plan):
    if not isinstance(group, dict) or group.keys() != FILES.keys():
        raise ValueError("A circuit requires interfaces, components and netlist together")
    slots = interfaces.bind(interfaces.slots(group["interfaces"]), plan)
    data = group["components"]
    if not isinstance(data, dict) or data.get("format_version") != 1:
        raise ValueError("Expected components format 1")
    records = skill_module("components").validate(data, plan)
    owners = {}
    for record in records["components"]:
        if record["verified"] is not None:
            raise ValueError("Generated components cannot claim human verification")
        for part in record["parts"]:
            owners[part] = record
    used = skill_module("electronics").project_connections(group["netlist"], records)
    nets = group["netlist"]["nets"]
    for slot in slots.values():
        owner = owners.get(slot.id)
        if not slot.requirement or slot.accepts != "motor_driver" or not owner or owner["kind"] != "purchased":
            raise ValueError(f"Slot {slot.id} needs a requirement and a purchased motor driver")
        item = interfaces.part(drive.driver(owner["part_number"]))
        if not slot.controls or item.control not in slot.controls:
            raise ValueError(f"Unsupported control scheme for {slot.id}")
        resolved = interfaces.resolve(slot, item)
        if resolved.mounting == "misaligned":
            raise ValueError(f"Mounting holes do not align for {slot.id}")
        if {pin["id"] for pin in owner["pins"]} != set(item.terminals):
            raise ValueError(f"Declare the catalog terminals for {slot.id}")
        for pin, net in resolved.pins:
            if used.get(f"{slot.id}.{pin}") != net:
                raise ValueError(f"{slot.id}.{pin} must connect to {net}")
            role = item.terminals[pin]
            if ".control_" in role and (len(nets[net]) != 2 or nets[net][0].startswith(slot.id + ".")):
                raise ValueError(f"{net} needs a dedicated controller output")
        for role, low, high in item.ratings:
            rail = slot.signals[role]
            source = nets[rail][0].split(".")[0]
            prop = "logic_voltage" if role == "logic_supply" else "voltage"
            value = owners[source]["properties"].get(prop)
            if source == slot.id or not value:
                raise ValueError(f"{rail} needs a source with {prop}")
            if not any(e.startswith(source + ".") for e in nets[slot.signals["return"]]):
                raise ValueError(f"{source} needs a common return")
            # The component validator already normalized values and tolerances to volts.
            spread = value["tolerance"]
            minimum = value.get("min", value.get("value"))
            maximum = value.get("max", value.get("value"))
            if minimum is None or maximum is None:
                raise ValueError(f"{rail} needs both voltage limits")
            if minimum - spread < low or maximum + spread > high:
                raise ValueError(f"{rail} exceeds the {low}–{high} V range for {slot.id}")


def read(project, owned):
    if not owned:
        return None
    if (project / "extras").is_symlink() or set(owned) != set(FILES.values()):
        raise ValueError("Invalid managed circuit files")
    group = {}
    for key, name in FILES.items():
        path = project / name
        content = path.read_bytes() if not path.is_symlink() and path.is_file() else None
        if content is None or hashlib.sha256(content).hexdigest() != owned[name]:
            raise ValueError(f"{name} changed outside Mango. Your edits have been preserved.")
        group[key] = json.loads(content)
    return group


def instructions():
    fields = ("number", "step_mm", "terminals", "control", "supply_v", "logic_v")
    boards = [{key: board[key] for key in fields if key in board} for board in drive.drivers()]
    return f"""For a supported motor driver you can also include circuit. Omit it to retain existing wiring.
Use circuit=null only when explicitly removing all driver slots on revision. Never replace read-only records.
A circuit has three objects: interfaces, components, netlist. All use format_version 1.
Interfaces use units mm, frames (ID to description) and slots. Each motor_driver slot needs id (plan part),
accepts, requirement, frame, datum [x,y] at the footprint centre, volume [w,d,h], rotations [0],
clearances (list of to/min/requirement), mounting_holes null, controls ["in_in","phase_enable"],
signals mapping terminal roles to net names, and optional ["logic_supply"] if unused.
Supported drivers with terminal roles and dimensions: {json.dumps(boards, separators=(",", ":"))}
Components has sources and components arrays. Each component needs id, name, kind purchased or printed,
parts (plan IDs), pins (id and function). Use part_number for the driver. Never claim verification.
Use properties.voltage or properties.logic_voltage on supply sources with value or min/max, unit V and
source ID. Estimate sources need id, kind estimate, date YYYY-MM-DD and note. Keep estimates explicit.
Netlist has profile project-v1 and nets mapping names to arrays of part.pin endpoints, source first.
Use every driver terminal exactly once. Share a common return and use separate control pins."""


def reconcile(payload, managed, before, state):
    """Omission preserves bindings. Explicit removal requires a revision without the old parts."""
    if "circuit" not in payload:
        if managed:
            validate(managed, payload["plan"])
            payload["circuit"] = managed
        return
    if payload["circuit"] is None:
        remaining = {p["id"] for p in payload["plan"]["parts"]}
        if (not managed or state["kind"] != "revision" or state.get("criteria") is not None
                or any(s["id"] in remaining for s in managed["interfaces"]["slots"])):
            raise ValueError("Remove generated wiring only when removing its driver parts")
    elif not managed and any(name in before for name in FILES.values()):
        raise ValueError("Existing component and wiring files are read-only")
