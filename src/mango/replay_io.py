"""Encoder observations and canonical CSV rows shared by ideal and motor replay."""

import math

from .virtual_controller import signals


def observations(case, tick, positions, silent):
    """Apply the same feedback faults to either model's whole encoder counts."""
    counts = []
    for i, position in enumerate(positions):
        if tick >= silent.get(i, case.ticks):
            counts.append(None)
            continue
        seen = -position if i in case.reversed else position
        counts.append(seen - sum(n for k, start, n in case.missed if k == i and tick >= start))
    return tuple(counts)


def columns(config):
    names = ["tick", "state", "move", "events", "fault"]
    for a in config.actuators:
        names += [f"{a.id}.{field}" for field in ("target", "setpoint", "observed", "drive", "output")]
    names += [pin for a in config.actuators for pin in a.control]
    return names


def shares(share):
    return " ".join(f"{name}:{value}" for name, value in share.items())


def row(config, tick, state, result, counts):
    """One trace row: the controller's state, outputs and pin levels after `tick`."""
    values = [tick, state.mode, state.move + 1 if state.mode == "running" else "", " ".join(result.events),
              state.fault]
    pins = {}
    for i, (levels, share) in enumerate(signals(config, result)):
        pins.update(levels)
        values += [
            "" if result.target is None else result.target[i],
            "" if result.setpoint is None else result.setpoint[i],
            "" if counts[i] is None else counts[i],
            result.drive[i],
            shares(share),
        ]
    return values + [pins[pin] for a in config.actuators for pin in a.control]


def _number(value, places):
    text = f"{value:.{places}f}"
    return "0." + "0" * places if text == "-0." + "0" * places else text


def world_columns(config):
    names = ["tick", "x_mm", "y_mm", "heading_deg", "tool_x_mm", "tool_y_mm"]
    return names + [f"{a.id}.{field}" for a in config.actuators for field in ("position", "speed")]


def world_row(tick, world):
    """Record the true state at the start of a tick, before any feedback faults."""
    x, y, yaw = world.pose
    tool_x, tool_y = world.tool()
    values = [tick, _number(x, 3), _number(y, 3), _number(math.degrees(world.model.start[2] + yaw), 3),
              _number(tool_x, 3), _number(tool_y, 3)]
    for position, speed in zip(world.position, world.speed, strict=True):
        values.extend((_number(position, 3), _number(speed, 1)))
    return values
