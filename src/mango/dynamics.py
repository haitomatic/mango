"""Deterministic dynamics of a differential drive in encoder-count coordinates.

Motor, per wheel at the gearbox output, with slow-decay PWM averaged over the period:
  torque = T (u - w / W) - friction,   u = duty x supply voltage / rated voltage
T and W are the stall torque and no-load speed of a frictionless motor, and friction is the torque
the motor spends at no load. With k = no-load current / stall current, T = stall torque / (1 - k),
W = no-load speed / (1 - k) and friction = k T. The model then reproduces all four published
ratings: no-load speed and current, stall torque and current. Braking keeps the back-EMF term;
coasting removes the motor torque.

Robot. Wheels roll without slipping, so the robot's mass and yaw inertia couple both wheels.
Rolling resistance adds Coulomb friction at each wheel. Friction is solved exactly for both wheels
at every step, so a wheel stays put until the motor overcomes it. Each step is implicit in the
back-EMF damping, with a fixed number of steps per tick; every case is repeated at half the step.
"""

import math
from dataclasses import dataclass, field

GRAVITY = 9.80665


class PlantError(ValueError):
    """The plant record is invalid."""


@dataclass
class Model:
    """The plant in count units: positions in counts, speeds in counts per second."""
    ids: tuple
    drive: tuple  # Generalized force per permille of duty, at stall
    damping: tuple  # Back-EMF damping per count/s while the bridge is on
    friction: tuple  # Coulomb friction, generalized force
    mass: tuple  # 2 x 2 mass matrix in counts
    mm: tuple  # Ground travel per count, signed
    track: float
    tool: tuple
    start: tuple  # x, y in mm and heading in radians
    left: int  # Index of the left wheel


def model(plant, *, drag=0.0, inertia=1.0, yaw_inertia=None):
    """Build the count-space model. `drag` adds friction at each wheel, in multiples of the motor's
    own. `inertia` scales the robot's mass and yaw inertia; `yaw_inertia` replaces the estimate."""
    if plant.get("status") != "resolved":
        raise PlantError(plant.get("reason") or "The plant is unresolved.")
    body, supply = plant["body"], plant["supply_v"]
    mass = body["mass_kg"] * inertia
    yaw = (body["yaw_inertia_kg_m2"] if yaw_inertia is None else yaw_inertia) * inertia
    track = plant["drive"]["track_mm"] / 1000
    sides = [a["side"] for a in plant["actuators"]]
    if sorted(sides) != ["left", "right"]:
        raise PlantError("The motor model needs one left and one right drive wheel.")
    drive, damping, friction, mm = [], [], [], []
    for a in plant["actuators"]:
        k = a["no_load_a"] / a["stall_a"]
        stall = a["stall_nm"] / (1 - k)  # Frictionless stall torque at the rated voltage
        top = a["no_load_rpm"] / 60 * a["counts_per_rev"] / (1 - k)  # Frictionless no-load counts/s
        radians = 2 * math.pi / a["counts_per_rev"]  # Shaft angle per count
        metres = abs(a["mm_per_count"]) / 1000
        drive.append(stall * supply / a["rated_v"] / 1000 * radians)
        damping.append(stall / top * radians)
        rolling = body["rolling_coefficient"] * mass * GRAVITY / 2 * metres
        friction.append(k * (1 + drag) * stall * radians + rolling)
        mm.append(a["mm_per_count"])
    # Kinetic energy m v^2 / 2 + I w^2 / 2, with ground speeds s = c q', v = (s_l + s_r) / 2 and
    # w = (s_r - s_l) / track. In counts the mass matrix is c_i c_j times the ground-speed one.
    same, cross_ = mass / 4 + yaw / track ** 2, mass / 4 - yaw / track ** 2
    c = [m / 1000 for m in mm]
    matrix = tuple(tuple(c[i] * c[j] * (same if i == j else cross_) for j in range(2)) for i in range(2))
    start = plant["start"]
    offset = (plant["tool"] or {"offset_mm": [0.0, 0.0]})["offset_mm"]
    return Model(tuple(a["id"] for a in plant["actuators"]), tuple(drive), tuple(damping), tuple(friction),
                 matrix, tuple(mm), plant["drive"]["track_mm"], tuple(offset),
                 (start["x_mm"], start["y_mm"], math.radians(start["heading_deg"])), sides.index("left"))


def _solve(a, b):
    """Solve the 2 x 2 system a x = b."""
    det = a[0][0] * a[1][1] - a[0][1] * a[1][0]
    return ((b[0] * a[1][1] - a[0][1] * b[1]) / det, (a[0][0] * b[1] - b[0] * a[1][0]) / det)


def _inverse(a):
    det = a[0][0] * a[1][1] - a[0][1] * a[1][0]
    return ((a[1][1] / det, -a[0][1] / det), (-a[1][0] / det, a[0][0] / det))


# A wheel can be stuck (0), moving forward (+1) or moving backward (-1).
# The order matters at the friction threshold. Build the nine possibilities once.
_MODES = tuple(
    ((x, y), tuple(i for i, sign in enumerate((x, y)) if sign == 0))
    for x in (0, 1, -1) for y in (0, 1, -1)
)


def friction_step(velocity, inverse, friction, h, held):
    """Velocities after one step of Coulomb friction, solved exactly for both wheels.

    `velocity` is the velocity the step would reach without friction and `inverse` the inverse of
    the step's effective mass matrix. A stuck wheel ends at rest with a friction force inside its
    limit; a sliding wheel feels its full friction and keeps its sign. `held` wheels are blocked and
    their force is unbounded. The positive definite mass makes the consistent mode unique.
    """
    for mode, stuck in _MODES:
        if (held[0] and mode[0]) or (held[1] and mode[1]):
            continue
        if len(stuck) == 2:
            force = _solve(inverse, (velocity[0] / h, velocity[1] / h))
        else:
            force = [friction[0] * mode[0], friction[1] * mode[1]]
            if stuck:
                s, f = stuck[0], 1 - stuck[0]
                force[s] = (velocity[s] / h - inverse[s][f] * force[f]) / inverse[s][s]
        if not all(held[i] or abs(force[i]) <= friction[i] * (1 + 1e-12) for i in stuck):
            continue
        after = [velocity[i] - h * (inverse[i][0] * force[0] + inverse[i][1] * force[1]) for i in range(2)]
        if all(after[i] * mode[i] > 0 for i in range(2) if mode[i]):
            return [0.0 if mode[i] == 0 else after[i] for i in range(2)]
    raise PlantError("No consistent friction state. The plant parameters are invalid.")


@dataclass
class World:
    """The robot's true state: shaft positions, speeds, and the drive-centre pose."""
    model: Model
    position: list = field(default_factory=lambda: [0.0, 0.0])
    speed: list = field(default_factory=lambda: [0.0, 0.0])
    pose: list = None

    def __post_init__(self):
        if self.pose is None:
            self.pose = [self.model.start[0], self.model.start[1], 0.0]

    def tool(self):
        x, y, yaw = self.pose
        dx, dy = self.model.tool
        return (x + dx * math.cos(yaw) - dy * math.sin(yaw), y + dx * math.sin(yaw) + dy * math.cos(yaw))

    def advance(self, drive, active, held, seconds, steps):
        """Hold `drive` (permille per wheel) for `seconds` in `steps` steps. `active` wheels have the
        bridge on (driving or braking); the others coast. Yields the tool point after each step."""
        m, h = self.model, seconds / steps
        damping = [m.damping[i] if active[i] else 0.0 for i in range(2)]
        effective = [[m.mass[i][j] + (h * damping[i] if i == j else 0.0) for j in range(2)] for i in range(2)]
        inverse = _inverse(effective)
        push = [h * m.drive[i] * drive[i] if active[i] else 0.0 for i in range(2)]
        for _ in range(steps):
            for i in range(2):
                if held[i]:
                    self.speed[i] = 0.0
            momentum = [m.mass[i][0] * self.speed[0] + m.mass[i][1] * self.speed[1] + push[i] for i in range(2)]
            free = [inverse[i][0] * momentum[0] + inverse[i][1] * momentum[1] for i in range(2)]
            self.speed = friction_step(free, inverse, m.friction, h, held)
            moved = [h * v for v in self.speed]
            self.position = [p + d for p, d in zip(self.position, moved)]
            left, right = (moved[i] * m.mm[i] for i in (m.left, 1 - m.left))
            ds, turn = (left + right) / 2, (right - left) / m.track
            x, y, yaw = self.pose
            half = turn / 2
            chord = ds * (1 - half * half / 6 if abs(half) < 1e-4 else math.sin(half) / half)
            direction = m.start[2] + yaw + half
            self.pose = [x + chord * math.cos(direction), y + chord * math.sin(direction), yaw + turn]
            yield self.tool()


def reading(position):
    """The whole count a quadrature encoder reports for a shaft position in counts."""
    return math.floor(position + 0.5)
