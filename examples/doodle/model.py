"""Doodle • millimetres, +Y forward, +Z up, marker tip at the origin."""

from math import cos, sin, tau
from pathlib import Path

from build123d import (
    Axis,
    Box,
    Color,
    Cone,
    Cylinder,
    Pos,
    Rot,
    Sphere,
    fillet,
    import_step,
)


def rounded_box(width, depth, height, radius):
    block = Box(width, depth, height)
    return fillet(block.edges().filter_by(Axis.Z), radius)


def build(params):
    axle = params["wheel_diameter"] / 2
    track = params["track"] / 2
    reference = "shaft_tip_offset" in params
    if reference:
        extras = Path(__file__).parent / "extras"
        gearmotor = Rot(-90, 0, 0) * import_step(extras / "motor.step")
    deck_bottom = axle + params.get("deck_rise", 5)
    deck_top = deck_bottom + params["deck_thickness"]
    parts = {}

    def place(key, solid, color):
        solid.label = key
        solid.color = Color(color)
        parts[key] = solid

    # Print the collar and deck together, flat side down.
    deck = Pos(0, 0, (deck_top + deck_bottom) / 2) * rounded_box(
        params["deck_width"], 84, params["deck_thickness"], 14
    )
    deck += Pos(0, 0, deck_top + 7) * Cylinder(8.5, 14)
    deck -= Pos(0, 0, deck_top) * Cylinder(params["bore"] / 2, 32)

    for side, sign in (("left", -1), ("right", 1)):
        # Two cable ties loop over the deck and under each motor.
        for x in (27, 40) if reference else (19, 32):
            for y in (-8.5, 8.5) if reference else (-8, 8):
                deck -= Pos(sign * x, y, deck_top) * Box(3.5, 2.5, 10)

        if reference:
            # STEP shaft tip is +19 mm from its datum. Face the connectors down.
            datum = track + params["shaft_tip_offset"] - 19
            facing = Rot(0, 0, 180 if sign < 0 else 0)
            motor = Pos(sign * datum, 0, axle) * facing * gearmotor
        else:
            motor = Pos(sign * 26, 0, axle) * Box(26, 12, 10)
            motor += Pos(sign * 44, 0, axle) * Cylinder(1.5, 10, rotation=(0, 90, 0))
        place(f"{side}_motor", motor, "#BCC6CD")

        # Six lightening holes leave a continuous rim and hub.
        wheel = Cylinder(axle, 8, rotation=(0, 90, 0))
        cutter = Cylinder(4, 10, rotation=(0, 90, 0))
        for i in range(6):
            theta = tau * i / 6
            wheel -= Pos(0, 12 * cos(theta), 12 * sin(theta)) * cutter
        wheel -= Cylinder(1.5, 10, rotation=(0, 90, 0))
        place(f"{side}_wheel", Pos(sign * track, 0, axle) * wheel, "#253448")

    place("deck", deck, "#FFB32C")
    # Smooth rounded trailing foot. The top face sits flush against the deck.
    foot = Pos(0, -31, 6) * Sphere(6)
    foot += Pos(0, -31, (deck_bottom + 6) / 2) * Cylinder(6, deck_bottom - 6)
    place("skid", foot, "#E9E8DE")

    # Clearance envelopes include mounting pads and component heights.
    if "pack_length" in params:
        pack = Box(params["pack_length"], params["pack_width"], params["pack_height"])
        place("battery", Pos(-9, -24, deck_top + params["pack_height"] / 2) * pack, "#516584")
        place("regulator", Pos(20, -32, deck_top) * import_step(extras / "regulator.step"), "#7057A6")
    else:
        place("battery", Pos(0, -24, deck_top + 6) * rounded_box(48, 24, 12, 4), "#516584")
    if reference:
        driver = import_step(extras / "driver.step")
        origin = Pos(params.get("driver_x", 23), params.get("driver_y", 14), deck_top)
        place("driver", origin * driver, "#3377BC")
        place("controller", Pos(-8, 24, deck_top + 4) * Box(55, 22, 8), "#088C81")
    else:
        place("controller", Pos(0, 24, deck_top + 4) * rounded_box(40, 22, 8, 3), "#088C81")
    pen = Pos(0, 0, 49) * Cylinder(params["marker_diameter"] / 2, 86)
    pen += Pos(0, 0, 3) * Cone(0.6, params["marker_diameter"] / 2, 6)
    place("marker", pen, "#F05445")
    return parts
