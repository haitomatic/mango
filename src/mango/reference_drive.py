"""Create the optional Doodle drive study from bundled demo sources and pinned local CAD."""

import hashlib
import json
from runpy import run_path

from . import DOODLE, interfaces, proposal, skill_module
from .drive import catalog, driver, drivers, vendor_bytes


def board_file(number):
    return "driver.step" if number == "2130" else "driver-2135.step"


def placement(record):
    """Resolve a catalog driver in the Doodle Drive deck slot. Raises if it cannot fit."""
    return interfaces.resolve(interfaces.doodle()["driver"], interfaces.part(record))


def wiring(template, record):
    """The profile's netlist with the driver's endpoints taken from its resolved roles."""
    board = placement(record)
    result = {"format_version": template["format_version"], "profile": template["profile"],
              "nets": proposal.rewire(template["nets"], board.instance, board.pins)}
    if record["number"] != "2130":
        result["driver"] = record["number"]  # Doodle netlists name any driver but the original
    result.update((key, value) for key, value in template.items() if key not in result)
    return result


def propose(project, candidate, number):
    """Check a catalog driver against the reviewed run before anything is rebuilt."""
    base = proposal.load(project, candidate)
    slot = interfaces.bind(interfaces.doodle(), base.plan)["driver"]
    return proposal.propose(base, slot, driver(number), drivers())


def propose_motor(project, candidate, number):
    """Check a catalog motor pair against the reviewed run before anything is rebuilt."""
    from .drive import motor_numbers

    base = proposal.load(project, candidate, measure=False)
    family = [catalog(n)["motor"] for n in motor_numbers()]
    return proposal.motor_pair(base, catalog(number)["motor"], family, driver=interfaces.doodle()["driver"].id)


def offered():
    """Every catalog driver for the declared slot, in catalog order. A proposal says which fit."""
    return drivers() if interfaces.doodle()["driver"].accepts == "motor_driver" else []


def load_models(directory, *, power=False, board="2130"):
    # Validate both inputs before reserving a project.
    parts = catalog(board=board)
    models = {
        "motor": vendor_bytes(directory / "motors.zip", parts["motor"]),
        "driver": vendor_bytes(directory / board_file(board), parts["driver"]),
    }
    if power:
        models["regulator"] = vendor_bytes(directory / "regulator.step", parts["regulator"])
    return models


INPUT_VERSION = 2


def layout(plan, parts, commands, *, version):
    motor = parts["motor"]
    scale = round(motor["gear_ratio"] * motor["encoder_counts_motor_rev"], 4)
    board = placement(parts["driver"])
    # Legacy 2130 plans relied on the model default and omitted the clearance check.
    if version >= 2 or parts["driver"]["number"] != "2130":
        x, y = board.origin
        plan["parameters"].update(driver_x=x, driver_y=y)
        for other, gap, requirement in board.clearances:
            plan["checks"].append({"id": f"{board.instance}_clearance", "kind": "gap", "requirement": requirement,
                                   "a": board.instance, "b": other, "min": gap})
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
            "id": board.instance,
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


def components(data, parts, scale, roles):
    motor, driver = parts["motor"], parts["driver"]
    for role in roles:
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
        part_number=motor["part_number"],
        notes="Estimated output scale from 12 encoder edges per motor turn times nominal ratio.",
    )
    drive["properties"].update(
        size=value(motor["step_mm"], "mm", "motor_cad"),
        voltage=value(motor["nominal_v"], "V", "motor"),
        mass=value(motor["mass_g"], "g", "motor"),
        no_load_current=value(motor["no_load_a"], "A", "motor"),
        no_load_speed=value(motor["no_load_rpm"], "rpm", "motor"),
        stall_current=value(motor["stall_a_estimate"], "A", "motor"),
        stall_torque=value(motor["stall_kgf_cm_estimate"], "kgf cm", "motor"),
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
    board = placement(driver)
    data["components"].append(
        {
            "id": "motor_driver",
            "name": driver["name"],
            "kind": "purchased",
            "parts": [board.instance],
            "part_number": driver["number"],
            "pins": [{"id": terminal, "function": net} for terminal, net in board.pins],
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


def power_profile(plan, records, parts):
    electrical = skill_module("electronics")
    pack, boost = parts["battery"], parts["regulator"]
    plan["name"] = "Doodle Power"
    length, width, height = pack["size_mm"]
    plan["parameters"].update(pack_length=length, pack_width=width, pack_height=height)
    plan["assumptions"][3] = (
        "Vendor STEP for motors, driver and boost board. Pack uses published body dimensions without leads."
    )
    plan["interfaces"][-1] = (
        "Pack feeds VSYS and regulator VIN. Boost output feeds driver VIN. Encoder supply is Pico 3V3."
    )
    plan["features"][-1]["operation"] = (
        "Place pack and boost board behind marker, Pico and driver in front."
    )
    battery = next(item for item in plan["parts"] if item["id"] == "battery")
    battery.update(name=pack["name"], material="1S LiPo", process="Published body envelope")
    plan["parts"].append(
        {"id": "regulator", "name": boost["name"], "material": "Populated PCB", "process": "Vendor STEP"}
    )
    plan["checks"].append(
        {
            "id": "pack_clearance",
            "requirement": "R1",
            "kind": "gap",
            "a": "battery",
            "b": "regulator",
            "min": 2,
        }
    )
    records["sources"].append(
        {
            "id": "battery",
            "kind": "datasheet",
            "date": parts["source_date"],
            "url": pack["specs"],
            "rights": "Manufacturer specifications, linked only",
        }
    )
    items = {r["id"]: r for r in records["components"]}
    items["mounting_pad"].update(quantity=4, notes="One per board and pack. Thickness unresolved.")
    items["battery_pack"].update(
        name=pack["name"],
        part_number="SPMX8001S30",
        pins=electrical.pins("battery", electrical.POWER),
        properties={
            "size": value(pack["size_mm"], "mm", "battery"),
            "mass": value(pack["mass_g"], "g", "battery"),
            "voltage": value(pack["nominal_v"], "V", "battery"),
            "capacity": value(pack["capacity_mah"], "mAh", "battery"),
            "continuous_current": value(pack["continuous_a"], "A", "battery"),
        },
        notes="Pack rating only. Connector limits, protection, switch, leads and voltage sag unresolved.",
    )
    records["components"].append(
        {
            "id": "boost",
            "name": boost["name"],
            "kind": "purchased",
            "parts": ["regulator"],
            "part_number": "4013",
            "revision": None,
            "status": "proposed",
            "pins": electrical.pins("regulator", electrical.POWER),
            "properties": {
                "size": value(boost["step_mm"], "mm", "regulator_cad"),
                "mass": value(boost["mass_g"], "g", "regulator"),
                "voltage": {
                    **value(boost["output_v"], "V", "regulator"),
                    "tolerance": boost["output_v"] * boost["accuracy_fraction"],
                },
                "continuous_current": None,
            },
            "notes": "Voltage describes output. Continuous output depends on input and cooling.",
        }
    )


def inputs(number, power, board="2130", *, version=INPUT_VERSION):
    """Derive all editable records from one catalog selection and the original Doodle."""
    if type(version) is not int or version not in (1, INPUT_VERSION):
        raise ValueError("Unknown drive input version")
    parts = catalog(number, board=board)
    output = {}
    plan = json.loads((DOODLE / "plan.json").read_text(encoding="utf-8"))
    records = json.loads((DOODLE / "components.json").read_text(encoding="utf-8"))
    scale = layout(plan, parts, run_path(str(DOODLE / "extras" / "square.py"))["commands"], version=version)
    electrical = skill_module("electronics")
    roles = ("motor", "driver", "regulator") if power else ("motor", "driver")
    components(records, parts, scale, roles)
    if power:
        power_profile(plan, records, parts)
        balance = {
            "format_version": 1,
            "estimated_g": {"deck": 35, "left_wheel": 14, "right_wheel": 14,
                            "skid": 4, "marker": 17, "controller": 5},
            "extras_g": 15.5,
        }
        output["extras/balance.json"] = balance
        load = {
            "rolling_coefficient": 0.03,
            "ramp_s": 0.15,
            "driver_efficiency": 0.90,
            "usable_fraction": 0.80,
        }
        # Preserve field order because input manifests hash the serialized bytes.
        output["extras/motion-load.json"] = (
            {"format_version": 1, "mass_kg": 0.15, "yaw_radius_m": 0.04, **load}
            if version == 1 else {"format_version": 2, **load, "inertia_source": "balance"}
        )
    netlist = wiring(electrical.template(electrical.POWER if power else electrical.PROFILE), parts["driver"])
    netlist["motor"] = number
    output.update({"plan.json": plan, "components.json": records, "extras/netlist.json": netlist})
    files = {name: json.dumps(data, indent=2) + "\n" for name, data in output.items()}
    power_guide = POWER_GUIDE if version == 1 else BALANCED_GUIDE
    files["guide.md"] = GUIDE.format(
        chip=parts["driver"]["name"].split()[-1],
        supply=power_guide if power else "VSYS has no source.", number=number, scale=scale,
    )
    if board == "2135":
        files["guide.md"] += (
            "\nPico 3V3 feeds VCC and MODE. GP2 and GP4 set direction, GP3 and GP5 set enable. "
            "Check the logic supply budget and terminal access before any physical use.\n"
        )
    return files


def configure(project, models, number="5133", board="2130"):
    from .workflow import write

    for name, text in inputs(number, "regulator" in models, board).items():
        write(project / name, text)
    for role, data in models.items():
        (project / "extras" / f"{role}.step").write_bytes(data)


def validate_drive(project, state):
    """Accept only shipped source, pinned CAD and records derived from the selected SKU.

    A stopped swap can leave a mix of the two generated versions. Reject any third
    value, including user edits, before continuing. Never run project code here.
    """
    from . import runner

    number, power = state["motor"], state["power"]
    board = state.get("driver", "2130")
    parts = catalog(number, board=board)
    version = state.get("drive_version", 1)
    target = inputs(number, power, board, version=version)
    previous = {}
    if state.get("replacing"):
        previous = inputs(state["replacing"], power, state.get("previous_driver", board), version=version)
    expected = {name: hashlib.sha256(text.encode()).hexdigest() for name, text in target.items()}
    for name in ("intent.txt", "model.py", "extras/square.py"):
        expected[name] = hashlib.sha256((DOODLE / name).read_bytes()).hexdigest()
    roles = ("motor", "driver", "regulator") if power else ("motor", "driver")
    for role in roles:
        expected[f"extras/{role}.step"] = parts[role]["step_sha256"]
    actual = {
        path.relative_to(project).as_posix(): runner._digest(path)
        for name in ("intent.txt", "model.py", "guide.md", "components.json", "plan.json", "extras")
        for path in runner._files(project / name)
    }
    if actual.keys() != expected.keys():
        raise ValueError("Unexpected drive files")
    for name, digest in actual.items():
        if digest == expected[name]:
            continue
        if name == "extras/driver.step" and state.get("previous_driver") and previous:
            if digest == driver(state["previous_driver"])["step_sha256"]:
                continue
        if name not in previous or digest != hashlib.sha256(previous[name].encode()).hexdigest():
            raise ValueError("Changed drive inputs")
    return target


def selection(state):
    """The catalog parts a drive session selects. Every generated input follows from these."""
    return {"motor": state["motor"], "driver": state.get("driver", "2130"), "power": state["power"]}


def requirements(plan):
    """Digest of what no part change may alter: the brief's requirements, build volume and target path."""
    kept = {"requirements": plan["requirements"], "build_volume_mm": plan.get("build_volume_mm"),
            "target": plan["motion"]["target"]}
    return hashlib.sha256(json.dumps(kept, sort_keys=True).encode()).hexdigest()


def models(chosen):
    """The pinned STEP hashes a selection writes into the project."""
    parts = catalog(chosen["motor"], board=chosen["driver"])
    roles = ("motor", "driver", "regulator") if chosen["power"] else ("motor", "driver")
    return {f"extras/{role}.step": parts[role]["step_sha256"] for role in roles}


def preserved(before, after, part):
    """The plan fields a change of one part would alter but must keep. Empty when it keeps them all."""
    keep = {
        "requirements": lambda plan: plan["requirements"],
        "build volume": lambda plan: plan.get("build_volume_mm"),
        "target and tolerance": lambda plan: plan["motion"]["target"],
    }
    if part == "driver":
        keep["motor selection"] = lambda plan: [p["name"] for p in plan["parts"] if p["id"].endswith("_motor")]
        keep["wheel commands"] = lambda plan: plan["motion"]["commands"]
    else:
        keep["driver selection"] = lambda plan: (
            [p["name"] for p in plan["parts"] if p["id"] == "driver"],
            plan["parameters"].get("driver_x"), plan["parameters"].get("driver_y"))
    return [name for name, read in keep.items() if read(before) != read(after)]


def cached_driver(project, number):
    part = driver(number)
    path = project.parent / "boards" / board_file(number)
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("Expected local driver models")
    return vendor_bytes(path, part)


def apply_change(project, state):
    from .workflow import write

    target = validate_drive(project, state)
    if state.get("previous_driver"):
        write(project / "extras/driver.step", cached_driver(project, state["driver"]))
    for name, text in target.items():
        if (project / name).read_bytes() != text.encode():
            write(project / name, text)


POWER_GUIDE = """The pack feeds Pico VSYS directly and the U3V40F6 boosts motor power.
Review power_study in electrical.json. The pack sweep, load fraction and auxiliary current
are sensitivity assumptions in extras/netlist.json. They do not establish actual robot demand.
See energy.json and energy.csv for a separate, ramped duty cycle. The editable values in
extras/motion-load.json assume 150 g total mass, 40 mm yaw radius of gyration, 0.03 rolling
resistance, 150 ms ramps, 90% driver efficiency and 80% usable capacity. Verify each assumption.
Review the six provisional part masses and combined allowance for wiring and mounts in
extras/balance.json. These estimates are independent of the energy scenario.
The pack envelope excludes leads. Connector limits, thermal margins and protection remain open."""


BALANCED_GUIDE = """The pack feeds Pico VSYS directly and the U3V40F6 boosts motor power.
Review the pack sweep and auxiliary current assumptions in electrical.json.
The duty cycle uses the estimated mass and yaw radius from balance.json.
Review the provisional masses and wiring allowance in extras/balance.json and
the rolling resistance, ramps, efficiency and usable capacity in extras/motion-load.json.
See energy.json and energy.csv for estimates. The pack envelope excludes leads.
Connector limits, thermal margins and protection remain open."""


GUIDE = """# Doodle Drive · digital study

The matched Pololu {number} pair uses {scale:g} encoder counts per output turn.
Open the preview and compare the two shafts, marker and driver against the original Doodle.
The 104 mm wheel spacing leaves room for the side connectors facing down. Inspect cable bends,
shaft flats, fasteners and board access separately. The Pico and pack are clearance estimates.

Run `python extras/square.py` to check command counts. Inspect trajectory.svg for the 50 mm square.
Replay assumes ideal rolling, instantaneous speed changes and no missed counts.

The proposed Pico controls a {chip} with one channel per motor. Both quadrature encoders feed
back to the Pico. Review the proposed GP2–GP9 assignments in connections.csv and the load estimates in
electrical.json. {supply} Supply regulation, loaded behavior and costs are open.
This is a software study only. The project and its snapshots contain vendor CAD. Check rights
before sharing any files or approval archives.
"""
