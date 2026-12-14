"""A deterministic virtual controller: one pure transition per integer tick.

`step(state, tick, sample, config)` returns the next state and the outputs held for the
following tick. Nothing reads a clock, a device or global state, so the same inputs always
give the same trace.

Order within one tick
1. Read the sample. A missing reading (None) keeps the last value.
2. A driven actuator whose count did not change counts one quiet tick. Any change resets it.
3. Apply at most one transition, highest first: fault > cancel > reset > start. A fault is
   requested by an event or detected while running, checked in this order: feedback lost on
   any actuator, an actuator more than `tracking` counts from its setpoint, or a move still off
   target `settle` ticks after its time elapsed. Every other event at that tick is recorded
   as ignored, so a reset and a start at the same tick leave the controller idle, waiting for a
   later start.
4. While running, advance the program. A move finishes once its ticks have elapsed and every
   actuator is within tolerance of its target and, with `rest`, no count changed this tick.
   The next move begins at that same tick.
5. Compute outputs. Running: feed-forward duty plus gain times the tracking error, plus the
   stall boost, clamped to ±1000 permille. Any other state commands zero on every channel.
   The stall boost starts at zero with each move. After the move's time, each quiet tick of an
   actuator outside tolerance adds `boost` permille toward its target. It returns to zero
   inside tolerance or once the error changes sign.
6. Friction compensation, for an actuator with a start duty s > 0: a nonzero command c becomes
   sign(c) (s + |c| (1000 - s) / 1000), rounded half up, so the smallest command still turns the
   motor. With no feed-forward and the actuator within tolerance, it holds still instead.

Format 1 contracts have no start duty, tracking limit, boost or rest, and run as they always did.

States: idle, running, done, cancelled, fault. Only start leaves idle. Only reset leaves done,
cancelled or fault, and returns to idle. A fault keeps its first reason until reset.
"""

import re
from dataclasses import dataclass

EVENTS = ("fault", "cancel", "reset", "start")  # Highest priority first
STATES = ("idle", "running", "done", "cancelled", "fault")
# H-bridge function for static input levels (input 1, input 2).
# IN/IN: TI DRV8833 SLVSAR1E Table 1 and DRV8835 SLVSB18H Table 3.
# PHASE/ENABLE (MODE high): DRV8835 SLVSB18H Table 4, keyed (PHASE, ENABLE).
# Outputs: forward OUT1 H, OUT2 L. reverse L, H. brake L, L. coast Z, Z.
TRUTH = {
    "in_in": {(0, 0): "coast", (0, 1): "reverse", (1, 0): "forward", (1, 1): "brake"},
    "phase_enable": {(0, 0): "brake", (1, 0): "brake", (0, 1): "forward", (1, 1): "reverse"},
}
FUNCTIONS = ("forward", "reverse", "brake", "coast")
_REASON = re.compile(r"[A-Za-z0-9_-]{1,64}")


@dataclass(frozen=True)
class Sample:
    counts: tuple  # Absolute encoder count per actuator, None when no reading arrived
    events: tuple = ()  # start, cancel, reset, or fault with an optional reason as fault:REASON


@dataclass(frozen=True)
class State:
    mode: str
    move: int  # Program index while running
    begun: int  # Tick the current move began
    base: tuple  # Travel of completed moves, relative to origin
    origin: tuple  # Counts when the program started
    last: tuple  # Last reading per actuator
    quiet: tuple  # Driven ticks without a count change, per actuator
    driving: tuple  # Whether each actuator was driven during the previous tick
    fault: str
    boost: tuple = ()  # Stall boost per actuator in permille, while running


@dataclass(frozen=True)
class Outputs:
    drive: tuple  # Signed permille per actuator. Zero stops the channel.
    stop: str  # How a zero drive stops: brake or coast
    setpoint: tuple | None  # Counts expected at the next tick, while running
    target: tuple | None  # Counts at the end of the current move, while running
    events: tuple  # Transitions taken and events ignored this tick


def initial(config, counts=None):
    """Power-up: idle, every channel stopped, counts referenced to the first reading."""
    n = len(config.actuators)
    counts = tuple(counts) if counts is not None else (0,) * n
    zero = (0,) * n
    return State("idle", -1, 0, zero, counts, counts, zero, (False,) * n, "", zero)


def ramp(counts, elapsed, ticks):
    """Travel after `elapsed` of `ticks`, at constant speed, rounded half away from zero."""
    sign = -1 if counts < 0 else 1
    return sign * ((2 * abs(counts) * elapsed + ticks) // (2 * ticks))


def _arrived(config, move, origin, base, last):
    return all(abs(o + b + c - seen) <= config.tolerance
               for o, b, c, seen in zip(origin, base, move.counts, last))


def _finished(config, move, origin, base, last, moved):
    return _arrived(config, move, origin, base, last) and not (config.rest and moved)


def _events(sample):
    for event in sample.events:
        name, colon, reason = event.partition(":")
        # A reason is a short identifier, so traces never need CSV quoting and firmware can store it.
        if name not in EVENTS or (colon and (name != "fault" or not _REASON.fullmatch(reason))):
            raise ValueError(f"Unknown controller event {event!r}")


def step(state, tick, sample, config):
    """Advance one tick. Returns (next state, outputs for the following tick)."""
    n = len(config.actuators)
    if len(sample.counts) != n or not all(c is None or type(c) is int for c in sample.counts):
        raise ValueError(f"Expected {n} integer counts or None")
    _events(sample)
    last = tuple(old if new is None else new for old, new in zip(state.last, sample.counts))
    quiet = tuple(q + 1 if was and (new is None or new == old) else 0
                  for q, was, new, old in zip(state.quiet, state.driving, sample.counts, state.last))
    moved = any(new is not None and new != old for new, old in zip(sample.counts, state.last))
    mode, fault, move, begun, base, origin = state.mode, state.fault, state.move, state.begun, state.base, state.origin

    detected = ""
    if mode == "running":
        lost = next((a.id for a, q in zip(config.actuators, quiet) if q >= config.timeout), None)
        current = config.program[move]
        now = min(tick - begun, current.ticks)
        behind = config.tracking and next(
            (a.id for a, o, b, c, seen in zip(config.actuators, origin, base, current.counts, last)
             if abs(o + b + ramp(c, now, current.ticks) - seen) > config.tracking), None)
        late = tick - begun - current.ticks >= config.settle and not _arrived(config, current, origin, base, last)
        detected = (f"feedback_lost:{lost}" if lost else f"tracking:{behind}" if behind else
                    f"timeout:move_{move + 1}" if late else "")
    pending = list(sample.events)
    accepted, notes = None, []
    requested = next((e for e in pending if e.partition(":")[0] == "fault"), None)
    if (requested or detected) and mode != "fault":
        accepted = requested
        fault = (requested.partition(":")[2] or "requested") if requested else detected
        mode = "fault"
        notes.append(f"fault:{fault}")
    elif mode != "fault" or not requested:
        for name, allowed, after in (("cancel", ("running",), "cancelled"),
                                     ("reset", ("fault", "cancelled", "done"), "idle"),
                                     ("start", ("idle",), "running")):
            if name in pending and mode in allowed:
                accepted, mode = name, after
                notes.append(name)
                break
        if accepted == "reset":
            fault = ""
        elif accepted == "start":
            move, begun, base, origin = 0, tick, (0,) * n, last
    if accepted is not None:
        pending.remove(accepted)
    notes.extend(f"ignored:{event}" for event in pending)

    if mode == "running":  # Advance through completed moves
        while True:
            current = config.program[move]
            elapsed = tick - begun
            if elapsed < current.ticks:
                break
            if not _finished(config, current, origin, base, last, moved):
                break
            base = tuple(b + c for b, c in zip(base, current.counts))
            move, begun = move + 1, tick
            if move == len(config.program):
                mode = "done"
                notes.append("done")
                break
            notes.append(f"move:{move + 1}")

    if mode != "running":
        stopped = State(mode, -1 if mode == "idle" else move, begun, base, origin, last, (0,) * n,
                        (False,) * n, fault, (0,) * n)
        stop = config.fault_stop if mode == "fault" else "brake"
        return stopped, Outputs((0,) * n, stop, None, None, tuple(notes))

    current = config.program[move]
    elapsed = tick - begun
    now = min(elapsed, current.ticks)
    drive, setpoint, target = [], [], []
    boost = list(state.boost) if elapsed and state.boost else [0] * n  # Each move starts without boost
    for i in range(n):
        travel = current.counts[i]
        start = origin[i] + base[i]
        error = start + ramp(travel, now, current.ticks) - last[i]
        ahead = start + ramp(travel, min(elapsed + 1, current.ticks), current.ticks)
        forward = 0
        if elapsed < current.ticks and travel:
            forward = current.duty[i] if travel > 0 else -current.duty[i]
        if abs(error) <= config.tolerance or (boost[i] and (boost[i] > 0) != (error > 0)):
            boost[i] = 0
        elif config.boost and quiet[i] and not forward:
            boost[i] = max(-1000, min(1000, boost[i] + (config.boost if error > 0 else -config.boost)))
        drive.append(compensate(max(-1000, min(1000, forward + config.gain * error + boost[i])), forward, error,
                                config.actuators[i].start, config.tolerance))
        setpoint.append(ahead)
        target.append(start + travel)
    driving = tuple(d != 0 for d in drive)
    after = State(mode, move, begun, base, origin, last, quiet, driving, fault, tuple(boost))
    return after, Outputs(tuple(drive), "brake", tuple(setpoint), tuple(target), tuple(notes))


def compensate(command, forward, error, start, tolerance):
    """Lift a nonzero command above the duty at which friction holds the motor (rule 6)."""
    if not start:
        return command
    if not forward and abs(error) <= tolerance:
        return 0
    if not command:
        return 0
    size = start + (abs(command) * (1000 - start) + 500) // 1000
    return size if command > 0 else -size


def levels(control, drive, stop):
    """Driver input high time in permille, (input 1, input 2), for one channel.

    IN/IN uses slow decay (SLVSAR1E Table 2): forward holds IN1 high and pulses IN2 low for the
    drive share, so the bridge alternates forward and brake. PHASE/ENABLE sets direction on
    PHASE and pulses ENABLE (SLVSB18H Table 4), which also alternates drive and brake.
    """
    if control == "in_in":
        if drive:
            return (1000, 1000 - drive) if drive > 0 else (1000 + drive, 1000)
        return (1000, 1000) if stop == "brake" else (0, 0)
    if control == "phase_enable":
        if drive:
            return (0, drive) if drive > 0 else (1000, -drive)
        if stop != "brake":
            raise ValueError("A PHASE/ENABLE driver cannot coast")
        return (0, 0)
    raise ValueError(f"Unsupported control scheme {control!r}")


def bridge(control, high):
    """Share of one PWM period in each bridge function, for edge-aligned inputs.

    Each input is high for the first `high[k]` permille of the period. The datasheet truth
    table gives the function of each interval. Returns {function: permille}, nonzero only.
    """
    table = TRUTH[control]
    edges = sorted({0, *high, 1000})
    share = {}
    for start, end in zip(edges, edges[1:]):
        state = tuple(int(start < h) for h in high)
        name = table[state]
        share[name] = share.get(name, 0) + end - start
    return {name: share[name] for name in FUNCTIONS if share.get(name)}


def signals(config, outputs):
    """Per actuator: controller pin levels and the bridge outputs they produce."""
    result = []
    for actuator, drive in zip(config.actuators, outputs.drive):
        high = levels(config.control, actuator.polarity * drive, outputs.stop)
        result.append((dict(zip(actuator.control, high)), bridge(config.control, high)))
    return result
