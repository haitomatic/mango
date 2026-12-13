"""Convert four strokes to signed encoder counts and replay them without hardware."""

import json
from math import cos, degrees, dist, pi, sin
from pathlib import Path


def commands(p):
    counts_per_mm = p["counts_per_rev"] / (pi * p["wheel_diameter"])
    forward = round(p["side_length"] * counts_per_mm)
    # Each wheel traces a quarter circle whose radius is half the track.
    turn = round(pi * p["track"] / 4 * counts_per_mm)
    for _ in range(4):
        yield "draw", forward, forward
        yield "pivot", -turn, turn


def simulate(p):
    mm_per_count = pi * p["wheel_diameter"] / p["counts_per_rev"]
    x, y, yaw = 0.0, 0.0, pi / 2
    # The acceptance target comes from the original prompt, independent of the plan.
    targets = iter([(0, 50), (-50, 50), (-50, 0), (0, 0)])
    errors = []
    print("Action    Left  Right       X       Y     Yaw")
    for action, left, right in commands(p):
        travel = (right + left) * mm_per_count / 2
        # Every command here is either pure translation or an in-place turn.
        x += travel * cos(yaw)
        y += travel * sin(yaw)
        yaw += (right - left) * mm_per_count / p["track"]
        if action == "draw":
            errors.append(dist((x, y), next(targets)))
        print(f"{action:6} {left:+7} {right:+6}  {x:6.2f}  {y:6.2f}  {degrees(yaw):6.1f}°")
    print(f"Worst corner error {max(errors):.2f} mm • closure {errors[-1]:.2f} mm")
    if max(errors) > 1:
        raise SystemExit("Outside the 1 mm ideal corner target")


if __name__ == "__main__":
    plan = Path(__file__).resolve().parents[1] / "plan.json"
    simulate(json.loads(plan.read_text(encoding="utf-8"))["parameters"])
