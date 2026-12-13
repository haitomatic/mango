"""Derive Doodle's encoder counts for a square and check that plan.json sends the same ones.

Mango replays the plan's commands in every build. See motion_path and motion_corners in the review
and trajectory.svg in the run folder.
"""

import json
from math import pi
from pathlib import Path


def commands(p):
    counts_per_mm = p["counts_per_rev"] / (pi * p["wheel_diameter"])
    forward = round(p["side_length"] * counts_per_mm)
    # Each wheel traces a quarter circle whose radius is half the track.
    turn = round(pi * p["track"] / 4 * counts_per_mm)
    for _ in range(4):
        yield "draw", forward, forward
        yield "pivot", -turn, turn


def check(plan):
    derived = list(commands(plan["parameters"]))
    listed = [
        (c.get("note"), c["counts"].get("left_drive"), c["counts"].get("right_drive"))
        for c in plan["motion"]["commands"]
    ]
    print("Stroke     Left  Right")
    for action, left, right in derived:
        print(f"{action:6} {left:+7} {right:+6}")
    if listed != derived:
        raise SystemExit("plan.json commands differ from these counts. Update motion.commands.")
    print(f"plan.json sends these {len(derived)} commands. Mango replays them in every build.")


if __name__ == "__main__":
    plan = Path(__file__).resolve().parents[1] / "plan.json"
    check(json.loads(plan.read_text(encoding="utf-8")))
