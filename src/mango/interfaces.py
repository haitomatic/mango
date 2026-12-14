"""Project slots and the catalog parts that fill them.

A project declares where a component may go and which signals it provides. The catalog
describes the purchased part: its STEP size and datum, terminals and ratings. Resolution
is pure: no Studio, file writes or network access.
"""

import json
import re
from dataclasses import dataclass
from math import isfinite
from pathlib import Path

FORMAT = 1
ROTATIONS = (0, 90, 180, 270)
HOLE_TOLERANCE_MM = 0.1
_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_ROLE = re.compile(r"[a-z0-9_]+(\.[a-z0-9_]+)?")
_FIELDS = {"format_version", "units", "frames", "slots"}
_SLOT_FIELDS = {"id", "accepts", "frame", "datum", "volume", "rotations", "clearances", "mounting_holes",
                "signals"}
_SLOT_OPTIONAL = {"optional", "requirement", "controls"}
CONTROLS = ("in_in", "phase_enable")
# Catalog voltage limits for each supply role a part can draw from
RATINGS = {"motor_supply": "supply_v", "logic_supply": "logic_v"}


class InterfaceError(ValueError):
    """The interface document itself is invalid. Nothing can be offered from it."""


class Incompatible(ValueError):
    """A valid part does not fit a valid slot."""


@dataclass(frozen=True)
class Slot:
    id: str
    accepts: str
    frame: str
    datum: tuple  # Footprint centre in the frame's XY plane
    volume: tuple  # Usable width, depth and height
    rotations: tuple
    clearances: tuple  # (instance, minimum gap, requirement)
    mounting_holes: tuple | None  # None means not recorded
    signals: dict  # role -> project net, in assignment order
    optional: frozenset
    requirement: str | None = None  # The requirement this slot serves
    controls: tuple | None = None  # Control schemes the project can drive, None if not declared


@dataclass(frozen=True)
class Part:
    number: str
    size: tuple
    terminals: dict  # terminal -> role
    mounting_holes: tuple | None
    control: str | None = None
    ratings: tuple = ()  # (role, low V, high V)
    connectors: tuple | None = None  # Not recorded for any catalog part yet


@dataclass(frozen=True)
class Resolution:
    instance: str
    number: str
    rotation: int
    origin: tuple  # Where the part's STEP datum goes in the slot frame
    pins: tuple  # (terminal, net) pairs
    mounting: str  # unverified, aligned or misaligned
    clearances: tuple


def unique_pairs(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise InterfaceError(f"Duplicate ID {key}")
        seen[key] = value
    return seen


def load(text):
    """Parse a project interface document. Duplicate keys are rejected, never overwritten."""
    try:
        data = json.loads(text, object_pairs_hook=unique_pairs)
    except json.JSONDecodeError as exc:
        raise InterfaceError(f"Interfaces are not valid JSON: {exc.msg}") from exc
    return slots(data)


def _number(value):
    return type(value) in (int, float) and isfinite(value)


def _point(value, length, what):
    if not isinstance(value, list) or len(value) != length or not all(_number(v) for v in value):
        raise InterfaceError(f"{what} needs {length} numbers in mm")
    return tuple(value)


def _holes(value, what):
    if value is None:
        return None
    if not isinstance(value, list) or not value:
        raise InterfaceError(f"{what} mounting holes need a list of [x, y] points or null")
    return tuple(_point(hole, 2, f"{what} mounting hole") for hole in value)


def slots(data):
    """Validate format 1 and return slots by instance ID, in declaration order."""
    if not isinstance(data, dict):
        raise InterfaceError("Expected an interface document")
    version = data.get("format_version")
    if type(version) is not int or version != FORMAT:
        raise InterfaceError(f"Unsupported interface format {version!r}. Mango reads format {FORMAT}.")
    if data.get("units") != "mm":
        raise InterfaceError(f"Interfaces use mm, not {data.get('units')!r}")
    if data.keys() != _FIELDS:
        raise InterfaceError(f"Unexpected interface fields {sorted(data.keys() ^ _FIELDS)}")
    frames = data["frames"]
    if not isinstance(frames, dict) or not frames or not all(
        _ID.fullmatch(k) and isinstance(v, str) and v.strip() for k, v in frames.items()
    ):
        raise InterfaceError("Each frame needs an ID and a description")
    if not isinstance(data["slots"], list) or not data["slots"]:
        raise InterfaceError("Declare at least one slot")
    result = {}
    for item in data["slots"]:
        if not isinstance(item, dict) or not _SLOT_FIELDS <= item.keys() <= _SLOT_FIELDS | _SLOT_OPTIONAL:
            raise InterfaceError(f"Each slot needs {sorted(_SLOT_FIELDS)} and may add {sorted(_SLOT_OPTIONAL)}")
        name = item["id"]
        if not _identifier(name):
            raise InterfaceError("Slot IDs use letters, digits, - and _")
        if name in result:
            raise InterfaceError(f"Duplicate slot ID {name}")
        result[name] = _slot(name, item, frames)
    return result


def _identifier(value):
    return isinstance(value, str) and _ID.fullmatch(value)


def _slot(name, item, frames):
    if not _identifier(item["accepts"]):
        raise InterfaceError(f"Slot {name} needs a catalog family")
    if not _identifier(item["frame"]) or item["frame"] not in frames:
        raise InterfaceError(f"Slot {name} uses undeclared frame {item['frame']!r}")
    volume = _point(item["volume"], 3, f"Slot {name} volume")
    if min(volume) <= 0:
        raise InterfaceError(f"Slot {name} volume must be positive")
    rotations = item["rotations"]
    if (not isinstance(rotations, list) or not rotations
            or any(type(r) is not int or r not in ROTATIONS for r in rotations)
            or len(set(rotations)) != len(rotations)):
        raise InterfaceError(f"Slot {name} rotations are distinct values from {list(ROTATIONS)}")
    clearances = []
    for gap in item["clearances"] if isinstance(item["clearances"], list) else [None]:
        if (not isinstance(gap, dict) or gap.keys() != {"to", "min", "requirement"}
                or not _identifier(gap["to"]) or gap["to"] == name or not _identifier(gap["requirement"])
                or not _number(gap["min"]) or gap["min"] < 0):
            raise InterfaceError(f"Slot {name} clearances need another instance, a minimum gap and a requirement")
        clearances.append((gap["to"], gap["min"], gap["requirement"]))
    signals, optional = item["signals"], item.get("optional", [])
    if not isinstance(signals, dict) or not signals or not all(
        _ROLE.fullmatch(role) and _identifier(net) for role, net in signals.items()
    ):
        raise InterfaceError(f"Slot {name} signals map roles to project nets")
    if (not isinstance(optional, list) or not all(isinstance(r, str) and r in signals for r in optional)
            or len(set(optional)) != len(optional)):
        raise InterfaceError(f"Slot {name} optional roles must be distinct declared signals")
    requirement = item.get("requirement")
    if requirement is not None and not _identifier(requirement):
        raise InterfaceError(f"Slot {name} requirement must be a requirement ID")
    controls = item.get("controls")
    if controls is not None and (not isinstance(controls, list) or not controls
                                 or any(c not in CONTROLS for c in controls) or len(set(controls)) != len(controls)):
        raise InterfaceError(f"Slot {name} controls are distinct values from {list(CONTROLS)}")
    return Slot(
        name, item["accepts"], item["frame"], _point(item["datum"], 2, f"Slot {name} datum"), volume,
        tuple(rotations), tuple(clearances), _holes(item["mounting_holes"], f"Slot {name}"),
        dict(signals), frozenset(optional), requirement, None if controls is None else tuple(controls),
    )


def bind(found, plan):
    """Bind slot and clearance references to the actual parts and requirements."""
    def ids(field):
        items = plan.get(field) if isinstance(plan, dict) else None
        if not isinstance(items, list) or not all(
            isinstance(item, dict) and _identifier(item.get("id")) for item in items
        ):
            raise InterfaceError(f"Expected plan {field} with IDs")
        return {item["id"] for item in items}

    parts, requirements = ids("parts"), ids("requirements")
    for slot in found.values():
        missing = [name for name in (slot.id, *(gap[0] for gap in slot.clearances)) if name not in parts]
        if missing:
            raise InterfaceError(f"Slot {slot.id} names {missing[0]}, which is not a part of this plan")
        for requirement in (slot.requirement, *(gap[2] for gap in slot.clearances)):
            if requirement is not None and requirement not in requirements:
                raise InterfaceError(f"Slot {slot.id} names unknown requirement {requirement}")
    return found


def part(record):
    """Read the interface fields of one catalog SKU."""
    number = record.get("number")
    if not _identifier(number):
        raise InterfaceError("Catalog parts need a part number")
    if record.get("step_datum") != "min_corner":
        raise InterfaceError(f"{number} needs its STEP datum at the minimum corner")
    size = _point(record.get("step_mm"), 3, f"{number} size")
    if min(size) <= 0:
        raise InterfaceError(f"{number} size must be positive")
    terminals = record.get("terminals")
    if not isinstance(terminals, dict) or not terminals or not all(
        _identifier(name) and isinstance(role, str) and _ROLE.fullmatch(role) for name, role in terminals.items()
    ):
        raise InterfaceError(f"{number} terminals map names to roles")
    control = record.get("control")
    if control is not None and control not in CONTROLS:
        raise InterfaceError(f"{number} control must be one of {list(CONTROLS)}")
    ratings = []
    for role, key in RATINGS.items():
        if key in record:
            low, high = _point(record[key], 2, f"{number} {key}")
            if low > high:
                raise InterfaceError(f"{number} {key} must run from low to high")
            ratings.append((role, low, high))
    return Part(number, size, dict(terminals), _holes(record.get("mounting_holes"), number), control,
                tuple(ratings))


def _turn(x, y, rotation):
    return {0: (x, y), 90: (-y, x), 180: (-x, -y), 270: (y, -x)}[rotation]


def _shown(values):
    return " × ".join(f"{v:g}" for v in values)


def footprint(item, rotation):
    width, depth, _ = item.size
    return (width, depth) if rotation in (0, 180) else (depth, width)


def place(slot, item):
    """The first allowed rotation in which the part fits, and where its STEP datum goes."""
    for rotation in slot.rotations:
        size = footprint(item, rotation)
        if size[0] <= slot.volume[0] and size[1] <= slot.volume[1] and item.size[2] <= slot.volume[2]:
            break
    else:
        raise Incompatible(
            f"{item.number} is {_shown(item.size)} mm and does not fit slot {slot.id} ({_shown(slot.volume)} mm)"
        )
    # The rotated bounding box is centred on the datum. Its minimum corner gives the offset.
    width, depth, _ = item.size
    corners = [_turn(x, y, rotation) for x in (0, width) for y in (0, depth)]
    low = [min(c[i] for c in corners) for i in (0, 1)]
    return rotation, tuple(round(slot.datum[i] - size[i] / 2 - low[i], 4) + 0.0 for i in (0, 1))


def assign(slot, item):
    """Map each terminal to the net its role uses in this project, in the slot's signal order."""
    for name, role in item.terminals.items():
        if role not in slot.signals:
            raise Incompatible(f"Slot {slot.id} has no {role} signal for {item.number} {name}")
    pins = []
    for role, net in slot.signals.items():
        matched = [name for name, wanted in item.terminals.items() if wanted == role]
        if not matched and role not in slot.optional:
            raise Incompatible(f"{item.number} has no terminal for {role}, which slot {slot.id} requires")
        pins += [(name, net) for name in matched]
    return tuple(pins)


def mounting(slot, item, rotation, origin):
    """A centred board says nothing about its holes. Compare them only when both are recorded."""
    if slot.mounting_holes is None or item.mounting_holes is None:
        return "unverified"
    placed = [tuple(o + t for o, t in zip(origin, _turn(*hole, rotation))) for hole in item.mounting_holes]
    matched = len(placed) == len(slot.mounting_holes) and all(
        any(max(abs(p[0] - h[0]), abs(p[1] - h[1])) <= HOLE_TOLERANCE_MM for p in placed)
        for h in slot.mounting_holes
    )
    return "aligned" if matched else "misaligned"


def resolve(slot, item):
    """Place a part in the first allowed rotation that fits and map each terminal to a net."""
    rotation, origin = place(slot, item)
    pins = assign(slot, item)
    return Resolution(slot.id, item.number, rotation, origin, pins, mounting(slot, item, rotation, origin),
                      slot.clearances)


def doodle():
    """The slot used by Doodle Drive projects, which predate project interface documents."""
    return load(Path(__file__).with_name("doodle_interfaces.json").read_text(encoding="utf-8"))
