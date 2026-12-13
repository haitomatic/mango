"""Create the optional Doodle drive study from bundled demo sources and pinned local CAD."""

import json
from runpy import run_path

from . import DOODLE, skill_module
from .drive import catalog, vendor_bytes


def load_models(directory):
    # Validate both inputs before reserving a project.
    parts = catalog()
    return {
        "motor": vendor_bytes(directory / "motors.zip", parts["motor"]),
        "driver": vendor_bytes(directory / "driver.step", parts["driver"]),
    }


def layout(plan, parts, commands):
    motor = parts["motor"]
    scale = round(motor["gear_ratio"] * motor["encoder_counts_motor_rev"], 4)
    plan["name"] = "Doodle Drive"
    params = plan["parameters"]
    params.update(track=104, deck_width=90, deck_rise=5.2, shaft_tip_offset=4.5, counts_per_rev=scale)
    plan["assumptions"][3] = "Vendor STEP for motors and driver. Other purchased parts use envelopes."
    items = {item["id"]: item for item in plan["parts"]}
    for side in ("left", "right"):
        items[f"{side}_motor"].update(name=f"{side.title()} {motor['name']}", process="Vendor STEP")
        plan["checks"].append(
            {
                "id": f"{side}_marker_gap",
                "requirement": "R3",
                "kind": "gap",
                "a": f"{side}_motor",
                "b": "marker",
                "min": 5,
            }
        )
    items["controller"].update(name="Raspberry Pi Pico SC0915", process="Estimated clearance")
    plan["parts"].append(
        {
            "id": "driver",
            "name": parts["driver"]["name"],
            "material": "Populated PCB",
            "process": "Vendor STEP",
        }
    )
    plan["interfaces"][-1] = (
        "Pico commands two independent driver channels and reads both encoders. Supply rails unresolved."
    )
    plan["features"][-1]["operation"] = (
        "Place pack, Pico envelope and driver clear of the marker and slots."
    )
    checks = {c["id"]: c for c in plan["checks"]}
    checks["running_fit"]["method"] = (
        "Review 104 mm track, hub retention, connector paths and mounting clearance."
    )
    for cmd, (note, left, right) in zip(plan["motion"]["commands"], commands(params), strict=True):
        cmd.update(note=note, counts={"left_drive": left, "right_drive": right})
    return scale


def value(number, unit, source):
    return {"value": number, "unit": unit, "source": source}


def components(data, parts, scale):
    motor, driver = parts["motor"], parts["driver"]
    for role in ("motor", "driver"):
        part = parts[role]
        data["sources"].extend(
            [
                {
                    "id": role,
                    "kind": "datasheet",
                    "date": parts["source_date"],
                    "url": part["specs"],
                    "rights": "Manufacturer specifications, linked only",
                },
                {
                    "id": role + "_cad",
                    "kind": "measurement",
                    "date": parts["source_date"],
                    "method": f"STEP bounds from {part['cad']} SHA256 {part['step_sha256']}",
                    "rights": "Local study only. Review vendor terms before sharing.",
                },
            ]
        )
    records = {record["id"]: record for record in data["components"]}
    drive = records["drive_motor"]
    drive.update(
        name=motor["name"],
        part_number="5133",
        notes="Estimated output scale from 12 encoder edges per motor turn times nominal ratio.",
    )
    drive["properties"].update(
        size=value(motor["step_mm"], "mm", "motor_cad"),
        voltage=value(motor["nominal_v"], "V", "motor"),
        mass=value(motor["mass_g"], "g", "motor"),
        no_load_current=value(motor["no_load_a"], "A", "motor"),
        no_load_speed=value(motor["no_load_rpm"], "rpm", "motor"),
        stall_current=value(motor["stall_a_estimate"], "A", "motor"),
        gear_ratio=value(motor["gear_ratio"], "", "motor"),
        counts_per_rev=value(scale, "count", "motor"),
    )
    records["drive_wheel"]["mounting"] = "Nominal 8 mm hub overlap. Flat and retention unresolved."
    records["glide"]["properties"]["size"] = value([12, 12, 25.2], "mm", "envelope")
    records["glide"]["mounting"] = "Under the deck at y = -31 mm"
    records["mounting_pad"].update(quantity=3, notes="Pack, Pico and driver. Pad thickness unresolved.")
    electrical = skill_module("electronics")
    data["sources"].append(
        {
            "id": "pico",
            "kind": "datasheet",
            "url": electrical.SOURCES["controller"],
            "date": parts["source_date"],
            "rights": "Manufacturer specifications, linked only",
        }
    )
    pico = records["controller"]
    pico["properties"]["logic_voltage"] = value(3.3, "V", "pico")
    pico.update(
        name="Raspberry Pi Pico",
        part_number="SC0915",
        pins=electrical.pins("controller"),
        notes="51 x 21 mm PCB plus estimated USB and height allowance. Proposed GPIO assignments in extras/netlist.json. "
        "https://datasheets.raspberrypi.com/pico/pico-datasheet.pdf",
    )
    pico["properties"]["size"] = value([55, 22, 8], "mm", "envelope")
    low, high = driver["supply_v"]
    data["components"].append(
        {
            "id": "motor_driver",
            "name": driver["name"],
            "kind": "purchased",
            "parts": ["driver"],
            "part_number": "2130",
            "pins": electrical.pins("driver"),
            "revision": None,
            "status": "proposed",
            "properties": {
                "size": value(driver["step_mm"], "mm", "driver_cad"),
                "mass": value(driver["mass_g"], "g", "driver"),
                "voltage": {"min": low, "max": high, "unit": "V", "source": "driver"},
                "continuous_current": value(driver["continuous_a_per_channel"], "A", "driver"),
                "peak_current": value(driver["peak_a_per_channel"], "A", "driver"),
            },
            "notes": "Ratings per channel, subject to thermal limits. One channel per motor.",
        }
    )


def configure(project, models):
    parts = catalog()
    extras = project / "extras"
    plan = json.loads((project / "plan.json").read_text(encoding="utf-8"))
    records = json.loads((project / "components.json").read_text(encoding="utf-8"))
    scale = layout(plan, parts, run_path(str(DOODLE / "extras" / "square.py"))["commands"])
    components(records, parts, scale)
    for name, data in (("plan", plan), ("components", records)):
        (project / f"{name}.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    (extras / "netlist.json").write_text(
        json.dumps(skill_module("electronics").template(), indent=2) + "\n", encoding="utf-8"
    )
    for role, data in models.items():
        (extras / f"{role}.step").write_bytes(data)
    (project / "guide.md").write_text(GUIDE, encoding="utf-8")


GUIDE = """# Doodle Drive · digital study

Open the preview and compare the two shafts, marker and driver against the original Doodle.
The 104 mm wheel spacing leaves room for the side connectors facing down. Inspect cable bends,
shaft flats, fasteners and board access separately. The Pico and pack are clearance estimates.

Run `python extras/square.py` to check command counts. Inspect trajectory.svg for the 50 mm square.
Replay assumes ideal rolling, instantaneous speed changes and no missed counts.

The proposed Pico controls a DRV8833 with one channel per motor. Both quadrature encoders feed
back to the Pico. Review the proposed GP2–GP9 assignments in connections.csv and the load estimates in
electrical.json. VSYS has no source. Supply regulation, loaded behavior and costs are open.
This is a software study only. The project and its snapshots contain vendor CAD. Check rights
before sharing any files or approval archives.
"""
