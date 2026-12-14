"""Controller contract: what a virtual controller needs from one reviewed candidate.

The contract is derived, never authored. It binds a candidate's saved plan, component
records, netlist and driver slot into one validated record that the controller runs on
integers alone: every unit conversion and rounding happens here, once. Validation rejects
the record before anything executes. Nothing here reads the Studio session, writes the
project or touches a device.

Conventions. Time counts integer ticks of `clock.tick_us` microseconds from power-up.
Travel counts encoder counts, signed in each actuator's plan direction. A drive command is
signed permille of full PWM: positive drives the motor's winding 1 high and winding 2 low.
That is the datasheet "forward" row when OUT1 feeds winding 1; crossed windings invert it.

Format 2 adds what a real gearmotor needs, found on the motor model in plant.py: each actuator's
start_permille, the drive below which friction holds the motor still; policy.tracking_limit_counts,
how far a wheel may stray from its setpoint before the controller stops; stall_boost_permille,
extra drive that frees a wheel friction stops short of its target; and rest_between_moves, which
lets the robot stop before the next move. Format 1 records still load, with all of them off, and
run exactly as before.
"""

import hashlib
import json
import math
import re
from dataclasses import dataclass
from fractions import Fraction

from . import drive, interfaces, skill_module

FORMAT = 2
FORMATS = (1, 2)  # Format 1 loads with friction compensation and the tracking limit off
CONTROLS = interfaces.CONTROLS  # The two-input schemes the signal layer can encode
STOPS = ("brake", "coast")
TICK_US = 10_000
# Default policy, tuned on the motor model across extra friction, inertia and yaw inertia for both
# Doodle motors. Gain 10 was the only gain that never finished off the path; boost 40 and a 20-tick
# timeout passed the most cases. The tracking limit is set per design: TRACKING_TICKS of the
# program's fastest travel, and never under TRACKING_MIN counts.
POLICY = {
    "feedback_timeout_ticks": 20,
    "settle_ticks": 20,
    "tolerance_counts": 2,
    "gain_permille_per_count": 10,
    "fault_stop": "brake",
    "tracking_limit_counts": 0,
    "stall_boost_permille": 40,
    "rest_between_moves": True,
}
TRACKING_TICKS = 10
TRACKING_MIN = 10
MIN_TIMEOUT_COUNTS = 2  # A moving wheel must produce at least this many counts per timeout window
_FIELDS = {"format_version", "source", "requirements", "target", "clock", "driver", "supply", "actuators",
           "program", "policy", "assumptions"}
_ACTUATOR = {"id", "part", "channel", "polarity", "counts_per_rev", "no_load_counts_per_s", "rated_v", "control",
             "feedback", "start_permille"}
_V1_ACTUATOR = _ACTUATOR - {"start_permille"}
_V1_POLICY = POLICY.keys() - {"tracking_limit_counts", "stall_boost_permille", "rest_between_moves"}
# What format 1 meant: the first policy, with none of the format 2 additions.
_V1_DEFAULTS = {"tracking_limit_counts": 0, "stall_boost_permille": 0, "rest_between_moves": False}
_CANDIDATE = re.compile(r"(?:[0-9]{3,}|inputs)-[0-9a-f]{12}")
_SHA = re.compile(r"[0-9a-f]{64}")
_PIN = re.compile(r"[A-Za-z0-9_-]{1,64}\.[A-Za-z0-9_-]{1,64}")
_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


class ContractError(ValueError):
    """The candidate cannot drive a virtual controller, or the record is invalid. Nothing ran."""


@dataclass(frozen=True)
class Actuator:
    id: str
    part: str
    channel: str
    polarity: int  # +1 when OUT1 feeds winding 1, -1 when the windings are crossed
    control: tuple  # Controller pins for the channel's control_1 and control_2 roles
    feedback: tuple  # Controller pins for encoder A and B
    start: int = 0  # Permille below which friction holds the motor still. 0 turns compensation off.


@dataclass(frozen=True)
class Move:
    note: str
    ticks: int
    counts: tuple  # Signed travel per actuator, in actuator order
    duty: tuple  # Unsigned feed-forward permille per actuator


@dataclass(frozen=True)
class Config:
    tick_us: int
    control: str  # in_in or phase_enable
    actuators: tuple
    program: tuple
    timeout: int
    settle: int
    tolerance: int
    gain: int
    fault_stop: str
    candidate: str
    tracking: int = 0  # Counts a wheel may trail or lead its setpoint while running. 0 turns it off.
    boost: int = 0  # Stall boost per quiet tick after a move's time, permille. 0 turns it off.
    rest: bool = False  # A move finishes only once no count changed that tick


def _require(condition, message):
    if not condition:
        raise ContractError(message)


def _int(value, low=None):
    return type(value) is int and (low is None or value >= low)


def load(data):
    """Validate a contract record and return the integer configuration the controller runs."""
    _require(isinstance(data, dict), "Expected a controller contract")
    version = data.get("format_version")
    _require(version in FORMATS and type(version) is int,
             f"Unsupported controller format {version!r}. Mango reads formats {', '.join(map(str, FORMATS))}.")
    fields, policy_fields = (_ACTUATOR, POLICY.keys()) if version == 2 else (_V1_ACTUATOR, _V1_POLICY)
    _require(data.keys() == _FIELDS, f"Unexpected controller fields {sorted(data.keys() ^ _FIELDS)}")
    source = data["source"]
    _require(isinstance(source, dict) and isinstance(source.get("candidate"), str)
             and _CANDIDATE.fullmatch(source["candidate"]), "The contract needs its source candidate ID")
    if source["candidate"].startswith("inputs-"):
        digest = source.get("manifest_sha256")
        _require(isinstance(digest, str) and _SHA.fullmatch(digest)
                 and source["candidate"] == "inputs-" + digest[:12], "Controller input fingerprint mismatch")
    clock = data["clock"]
    _require(isinstance(clock, dict) and clock.keys() == {"tick_us"} and _int(clock["tick_us"], 1),
             "clock.tick_us must be a positive whole number of microseconds")
    supply = data["supply"]
    _require(isinstance(supply, dict) and supply.keys() == {"source", "motor_v"}
             and (supply["motor_v"] is None or (type(supply["motor_v"]) in (int, float) and supply["motor_v"] > 0)),
             "supply needs source and a positive motor_v or null")
    _require(isinstance(data["assumptions"], list) and all(isinstance(a, str) for a in data["assumptions"]),
             "assumptions must be a list of text")
    driver = data["driver"]
    _require(isinstance(driver, dict) and driver.get("control") in CONTROLS,
             f"Unsupported control scheme {driver.get('control') if isinstance(driver, dict) else None!r}. "
             f"Use one of {list(CONTROLS)}.")
    control = driver["control"]

    items = data["actuators"]
    _require(isinstance(items, list) and items, "The contract needs at least one actuator")
    actuators, ids, channels, pins = [], set(), set(), {}
    for item in items:
        _require(isinstance(item, dict) and item.keys() == fields,
                 f"Each actuator needs exactly {sorted(fields)}")
        key = item["id"]
        _require(isinstance(key, str) and _ID.fullmatch(key), "Actuator IDs must be short identifiers")
        _require(key not in ids, f"Duplicate actuator {key}")
        _require(item["channel"] not in channels, f"Driver channel {item['channel']} drives two actuators")
        _require(item["polarity"] in (1, -1) and type(item["polarity"]) is int,
                 f"{key} polarity must be 1 or -1")
        for name in ("counts_per_rev", "no_load_counts_per_s", "rated_v"):
            value = item[name]
            _require((name == "rated_v" and value is None) or (type(value) in (int, float) and value > 0),
                     f"{key} needs a positive {name}")
        for role in ("control", "feedback"):
            group = item[role]
            _require(isinstance(group, list) and len(group) == 2 and all(isinstance(p, str) and _PIN.fullmatch(p)
                                                                        for p in group),
                     f"{key} {role} needs two instance.pin endpoints")
            for pin in group:
                _require(pin not in pins, f"{pin} is used by both {pins.get(pin)} and {key} {role}")
                pins[pin] = f"{key} {role}"
        start = item.get("start_permille", 0)
        _require(_int(start, 0) and start < 1000, f"{key} start_permille must be a whole number from 0 to 999")
        ids.add(key)
        channels.add(item["channel"])
        actuators.append(Actuator(key, item["part"], item["channel"], item["polarity"],
                                  tuple(item["control"]), tuple(item["feedback"]), start))
    owners = {pin.split(".")[0] for pin in pins}
    _require(len(owners) == 1, f"Control and feedback pins span {sorted(owners)}. Expected one controller.")
    order = [a.id for a in actuators]

    policy = data["policy"]
    _require(isinstance(policy, dict) and policy.keys() == policy_fields,
             f"policy needs exactly {sorted(policy_fields)}")
    for name in ("feedback_timeout_ticks", "settle_ticks"):
        _require(_int(policy[name], 1), f"policy.{name} must be a positive whole number")
    policy = {**_V1_DEFAULTS, **policy}
    for name in ("tolerance_counts", "gain_permille_per_count", "tracking_limit_counts", "stall_boost_permille"):
        _require(_int(policy[name], 0), f"policy.{name} must be a whole number, zero or more")
    tracking = policy["tracking_limit_counts"]
    _require(not tracking or tracking > policy["tolerance_counts"],
             "policy.tracking_limit_counts must be 0 (off) or above tolerance_counts")
    _require(policy["stall_boost_permille"] <= 1000, "policy.stall_boost_permille must be at most 1000")
    _require(type(policy["rest_between_moves"]) is bool, "policy.rest_between_moves must be true or false")
    _require(policy["fault_stop"] in STOPS, f"policy.fault_stop must be one of {list(STOPS)}")
    # TI SLVSB18H Table 4: with MODE high, ENABLE low brakes. No coast exists in PHASE/ENABLE mode.
    _require(not (control == "phase_enable" and policy["fault_stop"] == "coast"),
             "A PHASE/ENABLE driver cannot coast: ENABLE low brakes both outputs. Use fault_stop brake.")

    moves = data["program"]
    _require(isinstance(moves, list) and moves, "The program needs at least one move")
    program = []
    for index, move in enumerate(moves):
        where = f"program[{index}]"
        _require(isinstance(move, dict) and move.keys() == {"note", "ticks", "counts", "duty"},
                 f"{where} needs note, ticks, counts and duty")
        _require(isinstance(move["note"], str), f"{where}.note must be text")
        _require(_int(move["ticks"], 1), f"{where}.ticks must be a positive whole number")
        for field in ("counts", "duty"):
            _require(isinstance(move[field], dict) and move[field].keys() == set(order),
                     f"{where}.{field} needs exactly one value per actuator {order}")
        counts = tuple(move["counts"][key] for key in order)
        duty = tuple(move["duty"][key] for key in order)
        _require(all(type(c) is int for c in counts), f"{where}.counts must be whole counts")
        for key, travel, level in zip(order, counts, duty):
            _require(_int(level, 0) and level <= 1000, f"{where}.duty.{key} must be 0 to 1000 permille")
            _require((travel == 0) == (level == 0), f"{where}.duty.{key} must be zero exactly when it does not move")
            # A wheel moving this slowly would look like lost feedback before it produced two counts.
            _require(travel == 0 or abs(travel) * policy["feedback_timeout_ticks"] >= MIN_TIMEOUT_COUNTS * move["ticks"],
                     f"{where} moves {key} {abs(travel)} counts in {move['ticks']} ticks, too slowly for a "
                     f"{policy['feedback_timeout_ticks']}-tick feedback timeout")
        program.append(Move(move["note"], move["ticks"], counts, duty))
    return Config(clock["tick_us"], control, tuple(actuators), tuple(program), policy["feedback_timeout_ticks"],
                  policy["settle_ticks"], policy["tolerance_counts"], policy["gain_permille_per_count"],
                  policy["fault_stop"], source["candidate"], tracking, policy["stall_boost_permille"],
                  policy["rest_between_moves"])


# ---- Derivation from a reviewed candidate ----------------------------------------------------------


def _endpoint(nets, net, owner):
    """The single endpoint on a two-ended net that does not belong to `owner`."""
    _require(net in nets, f"The netlist has no {net} net")
    others = [e for e in nets[net] if not e.startswith(owner + ".")]
    _require(len(others) == 1, f"{net} must connect {owner} to exactly one other pin, not {others or 'none'}")
    return others[0]


def _ticks(seconds, tick_us, where):
    exact = Fraction(seconds).limit_denominator(1_000_000) * 1_000_000 / tick_us
    _require(exact.denominator == 1, f"{where} is {seconds:g} s, not a whole number of {tick_us} µs ticks")
    return int(exact)


def _duty(counts, ticks, tick_us, top):
    """Feed-forward permille: the commanded speed as a share of the supply-scaled no-load speed."""
    if counts == 0:
        return 0
    speed = Fraction(abs(counts) * 1_000_000, ticks * tick_us)
    share = speed * 1000 / Fraction(top)
    return max(1, int(share + Fraction(1, 2)))  # Round half up. Never zero for a moving wheel.


def _value(record, name):
    value = (record or {}).get("properties", {}).get(name) if record else None
    if not value:
        return None
    if value.get("value") is not None:
        return value["value"]
    low, high = value.get("min"), value.get("max")
    return None if low is None or high is None else (low + high) / 2


def _friction(record):
    """The duty share at which friction holds the motor: no-load over stall current, at rated voltage."""
    free, stall = _value(record, "no_load_current"), _value(record, "stall_current")
    if not free or not stall:
        return None
    _require(0 < free < stall, "A motor's no-load current must be positive and below its stall current")
    return free / stall


def derive(plan, records, netlist, slots, *, source, tick_us=TICK_US, policy=None):
    """Build and validate the contract for one candidate's inputs. Pure: no file or device I/O."""
    try:
        motion = skill_module("plan").motion(plan)
    except ValueError as exc:
        raise ContractError(f"The plan's motion is invalid: {exc}") from None
    _require(motion and motion["commands"] and motion["actuators"], "This design has no motion commands to run.")
    nets = (netlist or {}).get("nets")
    _require(isinstance(nets, dict) and nets, "This design has no wiring, so there is no controller to run.")
    drivers = [slot for slot in (slots or {}).values() if slot.accepts == "motor_driver"]
    _require(drivers, "This design declares no motor driver slot.")
    _require(len(drivers) == 1, "Virtual control supports one motor driver per design for now.")
    slot = drivers[0]
    _require(isinstance(records, dict), "This design has no component records.")
    try:
        checked = skill_module("components").validate(records, plan)
    except ValueError as exc:
        raise ContractError(f"The component records are invalid: {exc}") from None
    owners = {part: record for record in checked["components"] for part in record["parts"]}
    board = owners.get(slot.id)
    _require(board and board["kind"] == "purchased", f"{slot.id} needs a purchased motor driver record")
    try:
        item = interfaces.part(drive.driver(board.get("part_number")))
        resolved = interfaces.resolve(slot, item)
    except ValueError as exc:
        raise ContractError(f"{slot.id} cannot hold {board.get('part_number')}: {exc}") from None
    _require(item.control in CONTROLS, f"{item.number} has no supported control scheme")
    _require(not slot.controls or item.control in slot.controls,
             f"{slot.id} does not accept the {item.control} scheme of {item.number}")
    # Every driver terminal must sit on the net its role uses in this project.
    for terminal, net in resolved.pins:
        _require(f"{slot.id}.{terminal}" in nets.get(net, ()),
                 f"{slot.id}.{terminal} must connect to {net}")

    roles = {role: terminal for terminal, role in item.terminals.items()}
    motor_roles = {}
    for number in drive.motor_numbers():
        motor_roles[number] = {role: pin for pin, role in drive.catalog(number)["motor"]["terminals"].items()}
    channels = sorted({role.split(".")[0] for role in roles if "." in role})
    wired = {}  # Channel -> the two pins its outputs feed. An unused channel is simply absent.
    for channel in channels:
        ends = []
        for n in (1, 2):
            others = [e for e in nets.get(slot.signals.get(f"{channel}.output_{n}"), ())
                      if not e.startswith(slot.id + ".")]
            ends.extend(others[:1] if len(others) == 1 else [])
        if len(ends) == 2:
            wired[channel] = ends

    actuators = []
    for key, spec in motion["actuators"].items():
        part = spec["part"]
        record = owners.get(part)
        number = (record or {}).get("part_number")
        _require(number in motor_roles, f"{part} needs a catalog motor with encoder terminals for virtual control")
        pins = motor_roles[number]
        found = [c for c, ends in wired.items() if all(e.startswith(part + ".") for e in ends)]
        _require(len(found) == 1, f"{part} must be wired to exactly one {slot.id} channel")
        channel = found[0]
        terminals = [e.split(".", 1)[1] for e in wired[channel]]
        polarity = {(pins["winding_1"], pins["winding_2"]): 1, (pins["winding_2"], pins["winding_1"]): -1}.get(
            tuple(terminals))
        _require(polarity, f"{slot.id} channel {channel} must feed both windings of {part}")
        control = [_endpoint(nets, slot.signals[f"{channel}.control_{n}"], slot.id) for n in (1, 2)]
        feedback = []
        for phase in ("encoder_a", "encoder_b"):
            pin = f"{part}.{pins[phase]}"
            found = [name for name, ends in nets.items() if pin in ends]
            _require(found, f"{pin} has no controller input")
            _require(len(found) == 1, f"{pin} appears on {len(found)} nets")
            feedback.append(_endpoint(nets, found[0], part))
        rpm = _value(record, "no_load_speed")
        _require(rpm, f"{part} needs a no-load speed to size its drive command")
        actuators.append({
            "id": key, "part": part, "channel": channel, "polarity": polarity,
            "counts_per_rev": spec["counts_per_rev"],
            "no_load_counts_per_s": round(rpm / 60 * spec["counts_per_rev"], 6),
            "rated_v": _value(record, "voltage"), "control": control, "feedback": feedback,
            "friction": _friction(record),
        })

    # The motor supply source sets how fast a full-duty command turns the wheel.
    rail = slot.signals.get("motor_supply")
    source_pin = (nets.get(rail) or [None])[0] if rail else None
    source_part = source_pin.split(".")[0] if source_pin and not source_pin.startswith(slot.id + ".") else None
    supply_v = _value(owners.get(source_part), "voltage") if source_part else None
    uncompensated = []
    for actuator in actuators:
        share, rated = actuator.pop("friction"), actuator["rated_v"]
        ratio = rated / supply_v if supply_v and rated else 1
        actuator["start_permille"] = 0 if share is None else int(Fraction(share) * 1000 * Fraction(ratio)
                                                                 + Fraction(1, 2))
        _require(actuator["start_permille"] < 1000,
                 f"{actuator['part']} needs {actuator['start_permille'] / 10:g}% duty to overcome its own friction "
                 f"on this supply, so it cannot be driven.")
        if share is None:
            uncompensated.append(actuator["part"])

    program, clock, order = [], 0, [a["id"] for a in actuators]
    for index, command in enumerate(motion["commands"]):
        start = _ticks(command["start"], tick_us, f"Command {index + 1} start")
        ticks = _ticks(command["duration"], tick_us, f"Command {index + 1} duration")
        _require(start >= clock, f"Command {index + 1} starts before the previous one ends")
        if start > clock:
            program.append({"note": "wait", "ticks": start - clock, "counts": dict.fromkeys(order, 0),
                            "duty": dict.fromkeys(order, 0)})
        counts = {key: command["counts"].get(key, 0) for key in order}
        duty = {}
        for actuator in actuators:
            # Unloaded speed scales with supply voltage. Without both voltages assume the rated one.
            rated = actuator["rated_v"]
            top = actuator["no_load_counts_per_s"] * (supply_v / rated if supply_v and rated else 1)
            duty[actuator["id"]] = _duty(counts[actuator["id"]], ticks, tick_us, top)
            _require(duty[actuator["id"]] <= 1000,
                     f"Command {index + 1} asks {actuator['id']} for "
                     f"{abs(counts[actuator['id']]) * 1e6 / (ticks * tick_us):.0f} counts/s. The motor reaches "
                     f"about {top:.0f} counts/s unloaded.")
        program.append({"note": command["note"] or "move", "ticks": ticks, "counts": counts, "duty": duty})
        clock = start + ticks

    target = motion["target"]
    assumptions = [
        "Positive counts drive winding 1 high and winding 2 low. The physical rotation sense and encoder "
        "phase order are unverified.",
        "Feed-forward duty is the commanded speed over the no-load speed. Friction compensation adds the duty "
        "at which the motor's no-load current would flow at stall. Load and acceleration are left to feedback.",
        "The ideal-plant replay moves each driven wheel to the requested count by the next tick.",
    ]
    if uncompensated:
        assumptions.append(f"{', '.join(uncompensated)} has no published no-load and stall current, so friction "
                           "is not compensated.")
    if supply_v is None:
        assumptions.append("The motor supply has no recorded voltage. Duty assumes the motor's rated voltage, "
                           "so this run demonstrates control logic only.")
    # Allow a wheel to trail its setpoint by TRACKING_TICKS of the program's fastest travel.
    fastest = max(Fraction(abs(c), m["ticks"]) for m in program for c in m["counts"].values())
    tracking = max(TRACKING_MIN, math.ceil(fastest * TRACKING_TICKS))
    contract = {
        "format_version": FORMAT,
        "source": source,
        "requirements": plan["requirements"],
        "target": None if target is None else {"requirement": target["requirement"],
                                               "tolerance_mm": target["tolerance"]},
        "clock": {"tick_us": tick_us},
        "driver": {"instance": slot.id, "part_number": item.number, "control": item.control,
                   "decay": "slow"},
        "supply": {"source": source_part, "motor_v": supply_v},
        "actuators": actuators,
        "program": program,
        "policy": {**POLICY, "tracking_limit_counts": tracking, **(policy or {})},
        "assumptions": assumptions,
    }
    load(contract)
    return contract


def from_run(project, candidate):
    """Derive the contract from one reviewed run. Every input must match the run's manifest."""
    from . import proposal

    base = proposal.load(project, candidate, measure=False)
    run = project / "runs" / base.run
    listing = (run / "manifest.json").read_bytes()
    hashes = json.loads(listing)
    _require(hashlib.sha256(listing).hexdigest()[:12] == candidate.split("-")[1], "The run changed while reading")
    slots = base.slots
    if slots is None:
        # Doodle Drive and Power predate interface documents and use the bundled slot.
        profile = None
        name = "source/extras/netlist.json"
        if name in hashes:
            data = (run / name).read_bytes()
            _require(hashlib.sha256(data).hexdigest() == hashes[name], f"{name} differs from run {base.run}")
            profile = json.loads(data).get("profile")
        skill = skill_module("electronics")
        _require(profile in (skill.PROFILE, skill.POWER),
                 "This design has no motor driver wiring, so there is nothing to control yet.")
        slots = interfaces.bind(interfaces.doodle(), base.plan)
    names = ("source/plan.json", "source/components.json", "source/extras/netlist.json",
             "source/extras/interfaces.json")
    source = {
        "candidate": candidate,
        "manifest_sha256": hashlib.sha256(listing).hexdigest(),
        "files": {name: hashes[name] for name in names if name in hashes},
    }
    return derive(base.plan, base.records, {"nets": base.nets}, slots, source=source)


def dumps(contract):
    """Canonical bytes: sorted keys, two-space indent and a final newline."""
    return json.dumps(contract, indent=2, sort_keys=True) + "\n"
