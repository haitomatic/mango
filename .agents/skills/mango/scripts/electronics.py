"""Offline checks for the Doodle Drive v1 electrical profile. No device I/O."""

from dataclasses import asdict, dataclass
from html import escape
import re

PROFILE = "doodle-drive-v1"
POWER = "doodle-power-v1"
GPIO = {f"controller.GP{i}" for i in range(2, 10)}
PARTS = {"controller": "SC0915", "driver": "2130", "left_motor": "5133", "right_motor": "5133"}
SOURCES = {
    "controller": "https://datasheets.raspberrypi.com/pico/pico-datasheet.pdf",
    "driver": "https://www.pololu.com/product/2130",
    "encoder": "https://www.pololu.com/product/5133",
}


@dataclass(frozen=True)
class Finding:
    id: str
    status: str
    detail: str
    requirement: str = "R2"


def template(profile=PROFILE, driver="2130"):
    """Ordered endpoints are source first, except on common return."""
    if driver not in ("2130", "2135"):
        raise ValueError("Unsupported driver")
    phase_enable = driver == "2135"
    nets = {
        "return": ["battery.GND", "controller.GND", "driver.GND", "left_motor.GND", "right_motor.GND"],
        "motor_supply": ["battery.VOUT", "driver.VIN"],
        "system_supply": ["controller.VSYS"],
        "encoder_supply": ["controller.3V3", "left_motor.VCC", "right_motor.VCC"],
    }
    for index, (side, channel) in enumerate((("left", "A"), ("right", "B"))):
        for offset, phase in enumerate(("A", "B")):
            n = offset + 1
            pin = 2 * index + offset
            function = ("PHASE", "ENABLE")[offset] if phase_enable else f"IN{n}"
            nets[f"{side}_control_{n}"] = [f"controller.GP{2 + pin}", f"driver.{channel}{function}"]
            nets[f"{side}_winding_{n}"] = [f"driver.{channel}OUT{n}", f"{side}_motor.M{n}"]
            nets[f"{side}_encoder_{phase}"] = [f"{side}_motor.{phase}", f"controller.GP{6 + pin}"]
    result = {"format_version": 1, "profile": profile, "nets": nets}
    if phase_enable:
        result["driver"] = driver
        nets["encoder_supply"].extend(["driver.VCC", "driver.MODE"])
    if profile == POWER:
        nets["return"].append("regulator.GND")
        nets["system_supply"] = ["battery.VOUT", "controller.VSYS", "regulator.VIN"]
        nets["motor_supply"] = ["regulator.VOUT", "driver.VIN"]
        result["scenario"] = {"low_v": 3.3, "high_v": 4.2, "load_fraction": 0.3, "auxiliary_a": 0.1}
    return result


def pins(instance, profile=PROFILE, driver="2130"):
    result = []
    for net, endpoints in template(profile, driver)["nets"].items():
        for endpoint in endpoints:
            owner, name = endpoint.split(".")
            if owner == instance:
                result.append(
                    {"id": name, "function": net if endpoint not in GPIO else "Assignable GPIO"}
                )
    return result


def check_connections(data, instances):
    profile = data.get("profile") if isinstance(data, dict) else None
    driver = data.get("driver", "2130") if isinstance(data, dict) else "2130"
    reference = template(profile, driver)
    if isinstance(data, dict) and "motor" in data:
        if data["motor"] not in ("5133", "5135"):
            raise ValueError("Unsupported side-connector motor")
        reference["motor"] = data["motor"]
    if (
        not isinstance(data, dict)
        or data.keys() != reference.keys()
        or type(data["format_version"]) is not int
        or data["format_version"] != 1
        or profile not in (PROFILE, POWER)
        or not isinstance(data["nets"], dict)
    ):
        raise ValueError("Expected Doodle Drive netlist format 1")
    nets = data["nets"]
    expected = reference["nets"]
    if nets.keys() != expected.keys():
        raise ValueError(f"R2 net IDs differ from {profile}: {sorted(nets.keys() ^ expected.keys())}")
    required = dict(PARTS, driver=driver)
    if "motor" in data:
        required.update(left_motor=data["motor"], right_motor=data["motor"])
    if profile == POWER:
        required.update(battery="SPMX8001S30", regulator="4013")
    elif "regulator" in instances:
        raise ValueError("R2 regulator requires the powered netlist")
    for instance, number in required.items():
        if instances.get(instance, {}).get("part_number") != number:
            raise ValueError(f"R2 {instance} requires {number} for {profile}")
    used = {}
    errors = []
    for name, pattern in expected.items():
        endpoints = nets[name]
        if not isinstance(endpoints, list) or not all(isinstance(p, str) for p in endpoints):
            raise ValueError(f"R2 {name} needs an array of instance.pin strings")
        for pin in endpoints:
            owner, _, label = pin.partition(".")
            if label not in {p["id"] for p in instances.get(owner, {}).get("pins", [])}:
                errors.append(f"{name} unknown pin {pin}")
            if pin in used:
                errors.append(f"{name} reuses {pin} from {used[pin]}")
            used[pin] = name
        if name == "return":
            valid = sorted(endpoints) == sorted(pattern)
        elif profile == PROFILE and name == "motor_supply":
            valid = endpoints in (pattern, ["driver.VIN"], [*pattern, "controller.VSYS"])
        elif (
            profile == PROFILE and name == "system_supply" and "controller.VSYS" in nets["motor_supply"]
        ):
            valid = not endpoints
        else:
            valid = len(endpoints) == len(pattern) and all(
                actual in GPIO if wanted in GPIO else actual == wanted
                for actual, wanted in zip(endpoints, pattern)
            )
        if not valid:
            errors.append(f"{name} got {endpoints}, expected {pattern} with assignable GPIO")
    return Finding(
        "electrical_connections",
        "fail" if errors else "pass",
        ". ".join(errors) or f"{len(nets)} nets match {profile} including common return.",
    )


def scalar(record, key):
    prop = record["properties"].get(key)
    if not prop or prop["tolerance"] or prop["evidence"] == "estimate":
        return None
    return prop.get("value")


PROJECT = "project-v1"


def project_connections(data, records):
    """Check a project netlist against resolved component instances, without a fixed board layout."""
    if (not isinstance(data, dict) or data.keys() != {"format_version", "profile", "nets"}
            or type(data["format_version"]) is not int or data["format_version"] != 1
            or data["profile"] != PROJECT or not isinstance(data["nets"], dict) or not data["nets"]):
        raise ValueError("Expected project-v1 wiring with named nets")
    pins = {part + "." + pin["id"] for item in records["components"]
            for part in item["parts"] for pin in item["pins"]}
    used = {}
    for name, endpoints in data["nets"].items():
        if (not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name)
                or not isinstance(endpoints, list) or len(endpoints) < 2):
            raise ValueError(f"Expected a named net with at least two endpoints for {name}")
        for endpoint in endpoints:
            if not isinstance(endpoint, str) or endpoint not in pins:
                raise ValueError(f"Unknown pin {endpoint} on {name}")
            if endpoint in used:
                raise ValueError(f"Pin {endpoint} repeated on {used[endpoint]} and {name}")
            used[endpoint] = name
    return used


def analyze(data, records, plan):
    """Use validated, unit-normalized component records. Unknowns never count as zero."""
    if isinstance(data, dict) and data.get("profile") == PROJECT:
        if not records:
            raise ValueError("Project wiring requires components.json")
        used = project_connections(data, records)
        review = Finding("electrical_connections", "manual",
                         f"{len(used)} endpoints map to declared pins. Review power, loads and signal behavior.",
                         None)
        return {"format_version": 1, "profile": PROJECT, "nets": data["nets"], "checks": [asdict(review)]}
    if not records or "R2" not in {r["id"] for r in plan["requirements"]}:
        raise ValueError("Doodle Drive netlist requires components.json and R2")
    instances = {part: item for item in records["components"] for part in item["parts"]}
    findings = [check_connections(data, instances)]
    nets = data["nets"]
    if "battery" not in instances:
        raise ValueError("R2 motor_supply needs a battery record")
    battery = instances["battery"]
    supply = scalar(battery, "voltage") if "battery.VOUT" in nets["motor_supply"] else None
    logic = scalar(instances["controller"], "logic_voltage")
    motor = instances["left_motor"]
    if motor is not instances["right_motor"]:
        raise ValueError("R2 requires the matched motor pair in a single component record")
    nominal = scalar(motor, "voltage")
    driver = instances["driver"]
    limits = driver["properties"].get("voltage") or {}
    if limits.get("evidence") == "estimate" or limits.get("tolerance"):
        limits = {}
    low, high = limits.get("min"), limits.get("max")
    limit = scalar(driver, "continuous_current")
    stall = scalar(motor, "stall_current")
    free = scalar(motor, "no_load_current")

    def shown(value):
        return value if value is not None else "unknown"

    def check(key, detail, *inputs, predicate):
        status = "manual"
        if None not in inputs:
            status = "pass" if predicate(*inputs) else "fail"
        findings.append(Finding("electrical_" + key, status, detail))

    check(
        "logic",
        f"encoder_supply controller.3V3 powers both encoder pull-ups. "
        f"Require the Pico 3.3 V GPIO domain, got {shown(logic)} V.",
        logic,
        predicate=lambda v: v == 3.3,
    )
    check(
        "channel",
        f"driver.AOUT and BOUT each drive one motor. Estimated stall {shown(stall)} A "
        f"vs conditional continuous rating {shown(limit)} A per channel.",
        stall,
        limit,
        predicate=lambda demand, rating: 0 < demand <= rating,
    )
    peak = None if stall is None else round(2 * stall, 6)
    extra = {}
    if driver["part_number"] == "2135":
        check(
            "driver_logic", "DRV8835 VCC and MODE use the 3.3 V rail for phase/enable control.",
            logic, predicate=lambda v: 1.8 <= v <= 7,
        )
    sources = dict(SOURCES, driver="https://www.pololu.com/product/" + driver["part_number"],
                   encoder="https://www.pololu.com/product/" + motor["part_number"])
    if data["profile"] == POWER:
        from power import Boost, study

        regulator = instances["regulator"]
        voltage = regulator["properties"].get("voltage")
        stage = None
        if voltage and "value" in voltage and voltage["evidence"] != "estimate":
            stage = Boost(voltage["value"], voltage["tolerance"], (0.90, 0.95))
        for key, item in (("battery", battery), ("regulator", regulator)):
            prop = item["properties"].get("voltage")
            if prop:
                sources[key] = records["sources"][prop["source"]].get("url")
        power = study(
            data["scenario"],
            scalar(battery, "voltage"),
            stage,
            None if free is None else 2 * free,
            peak,
            scalar(battery, "continuous_current"),
        )
        extra["power_study"] = power
        rail = power.get("rail_v")
        check(
            "motor_supply",
            f"motor_supply regulator.VOUT {rail} V to driver.VIN "
            f"({shown(low)}–{shown(high)} V), motor nominal {shown(nominal)} V.",
            rail,
            nominal,
            low,
            high,
            predicate=lambda r, rated, minimum, maximum: (
                minimum <= r[0] <= r[1] <= maximum and stage.output_v == rated
            ),
        )
        check(
            "system_supply",
            "system_supply battery.VOUT nominal must match controller.VSYS "
            "(1.8–5.5 V) and regulator.VIN startup (2.7–6 V).",
            power["pack_nominal_v"],
            predicate=lambda v: 2.7 <= v <= 5.5,
        )
        sweep = data["scenario"]
        outside = sweep["low_v"] < 2.7 or sweep["high_v"] > 5.5
        findings.append(
            Finding(
                "electrical_sweep",
                "fail" if outside else "manual",
                "system_supply scenario must stay within 2.7–5.5 V. Actual battery range and sag unknown.",
            )
        )
        rating = power["pack_rating_a"]
        cases = power["cases"]
        over = bool(cases) and rating is not None and cases["stall"]["pack_a"][1] > rating
        findings.append(
            Finding(
                "electrical_capacity",
                "fail" if over else "manual",
                f"system_supply battery.VOUT rating {shown(rating)} A. "
                + (
                    "Estimated stall exceeds pack rating."
                    if over
                    else "See power_study for estimated demand. Connector and converter limits unresolved."
                ),
            )
        )
    else:
        check(
            "motor_supply",
            f"motor_supply battery.VOUT to driver.VIN needs {shown(low)}–{shown(high)} V "
            f"and {shown(nominal)} V nominal motor operation. Source {shown(supply)} V.",
            supply,
            nominal,
            low,
            high,
            predicate=lambda v, rated, minimum, maximum: minimum <= v <= maximum and v == rated,
        )
        shared = "controller.VSYS" in nets["motor_supply"]
        system = supply if shared else None
        system_net = "motor_supply" if shared else "system_supply"
        check(
            "system_supply",
            f"{system_net} controller.VSYS needs 1.8–5.5 V. Source {shown(system)} V.",
            system,
            predicate=lambda v: 1.8 <= v <= 5.5,
        )
        capacity = scalar(battery, "continuous_current") if supply is not None else None
        check(
            "capacity",
            f"motor_supply battery.VOUT continuous rating {shown(capacity)} A vs "
            f"{shown(peak)} A estimated simultaneous stall. Motor-only comparison.",
            capacity,
            peak,
            predicate=lambda available, demand: available >= demand > 0,
        )
    findings.append(
        Finding(
            "electrical_load",
            "manual",
            "Loaded motion, logic current, losses, signal thresholds and thermal margins unresolved.",
        )
    )
    return {
        "format_version": 1,
        "profile": data["profile"],
        "sources": sources,
        **extra,
        "nets": nets,
        "motor_part_number": motor["part_number"],
        "driver_part_number": driver["part_number"],
        "motor_budget": {
            "formula": "2 × drive_motor current at nominal voltage, excluding all other loads",
            "nominal_v": nominal,
            "channel_continuous_a": limit,
            "stall_per_motor_a": stall,
            "no_load_pair_a": None if free is None else round(2 * free, 6),
            "stall_pair_a": peak,
            "loaded_pair_a": None,
            "total_pack_a": None,
        },
        "checks": [asdict(item) for item in findings],
    }


def connections(nets):
    """connections.csv rows, one per endpoint, from the same nets the schematic draws."""
    return [["net", "instance", "pin"], *([net, *pin.split(".", 1)] for net, pins in nets.items() for pin in pins)]


def schematic(nets):
    """Logical connectivity only. Each branch shares the endpoint at the left."""
    lines = []
    y = 106
    for name, pins_on_net in nets.items():
        if not pins_on_net:
            continue
        missing = name in {"motor_supply", "system_supply"} and len(pins_on_net) == 1
        endpoints = ["Unassigned", *pins_on_net] if missing else pins_on_net
        color = "#ffc46b" if missing else "#63dac7" if "supply" in name else "#94baff"
        lines.append(f'<text x="32" y="{y}" fill="{color}">{escape(name)}</text>')
        lines.append(f'<text x="270" y="{y}">{escape(endpoints[0])}</text>')
        start = y - 5
        for target in endpoints[1:]:
            lines.append(f'<path d="M490 {start} H540 V{y - 5} H610" stroke="{color}" fill="none"/>')
            lines.append(f'<text x="630" y="{y}">{escape(target)}</text>')
            y += 29
        y += 12
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 {y + 12}" '
        'font-family="monospace" font-size="16" fill="#e9edf4">'
        '<rect width="100%" height="100%" fill="#101823"/>'
        '<text x="32" y="40" font-size="21">Doodle · proposed connections</text>'
        '<text x="32" y="66" fill="#aec0d4">Logical nets only. See electrical.json for limits and unresolved supplies.</text>'
        + "".join(lines)
        + "</svg>"
    )
