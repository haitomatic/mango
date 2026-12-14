"""Estimate a repeated differential-drive duty cycle without changing kinematic verification."""

from dataclasses import asdict, dataclass, fields
from math import copysign, isfinite, pi


@dataclass(frozen=True)
class Load:
    mass_kg: float
    yaw_radius_m: float
    rolling_coefficient: float
    ramp_s: float
    driver_efficiency: float
    usable_fraction: float

    @classmethod
    def read(cls, data):
        keys = {f.name for f in fields(cls)}
        if (
            not isinstance(data, dict)
            or set(data) != keys | {"format_version"}
            or type(data["format_version"]) is not int
            or data["format_version"] != 1
        ):
            raise ValueError("Expected motion-load.json format 1 with all load assumptions")
        values = {key: data[key] for key in keys}
        if not all(type(v) in (float, int) and isfinite(v) and v >= 0 for v in values.values()):
            raise ValueError("Load assumptions must be finite, nonnegative numbers")
        load = cls(**values)
        if (
            min(load.mass_kg, load.yaw_radius_m, load.ramp_s) <= 0
            or not 0 < load.driver_efficiency <= 1
            or not 0 < load.usable_fraction <= 1
        ):
            raise ValueError("Mass, yaw radius and ramp must be positive. Fractions must be in (0, 1].")
        return load


@dataclass(frozen=True)
class Motor:
    voltage: float
    free_rpm: float
    free_a: float
    stall_a: float
    stall_nm: float

    def phase(self, start_rpm, end_rpm, torque_nm):
        """Mean winding current, positive input watts and peak absolute duty for a linear ramp."""
        if start_rpm == end_rpm == torque_nm == 0:
            return 0.0, 0.0, 0.0
        fraction = torque_nm / self.stall_nm
        winding = copysign(self.free_a, start_rpm + end_rpm) + fraction * (self.stall_a - self.free_a)
        duties = [rpm / self.free_rpm + fraction for rpm in (start_rpm, end_rpm)]
        low, high = sorted(duty * self.voltage * winding for duty in duties)
        # No regeneration. Integrate only the triangle above zero when power changes sign.
        if low < 0 < high:
            watts = high**2 / (2 * (high - low))
        else:
            watts = max(0.0, (low + high) / 2)
        return winding, watts, max(map(abs, duties))


def phases(segment, ramp_s):
    """Rescale both wheels together. Integrating the trapezoid preserves arc length and yaw."""
    duration = segment.end - segment.start
    if not segment.speed and not segment.turn:
        yield "idle", duration, 0.0, 0.0
        return
    ramp = min(ramp_s, duration / 2)
    peak = duration / (duration - ramp)
    yield "accelerate", ramp, 0.0, peak
    if duration > 2 * ramp:
        yield "cruise", duration - 2 * ramp, peak, peak
    yield "brake", ramp, peak, 0.0


def intervals(replay, load, motor):
    """Each phase has constant wheel torque. Report mean speed and check duty at both ends."""
    drive = replay.spec["drive"]
    radius = drive["wheel_diameter"] / 2000
    track = drive["track"] / 1000
    inertia = load.mass_kg * load.yaw_radius_m**2
    rolling = load.rolling_coefficient * load.mass_kg * 9.80665 / 2
    for index, segment in enumerate(replay.segments):
        t = segment.start
        speed = segment.speed / 1000
        turn = segment.turn
        mode = ("arc" if speed else "pivot") if turn else ("straight" if speed else "idle")
        for phase, dt, a, b in phases(segment, load.ramp_s):
            rate = (b - a) / dt
            row = {"segment": index, "motion": mode, "phase": phase, "start_s": t, "duration_s": dt}
            watts, duty, peak_rpm = 0.0, 0.0, 0.0
            for side, sign in (("left", -1), ("right", 1)):
                velocity = speed + sign * track * turn / 2
                force = load.mass_kg * speed * rate / 2 + sign * inertia * turn * rate / track
                if velocity:
                    force += copysign(rolling, velocity)
                torque = force * radius
                rpm = velocity * 30 / (pi * radius)
                mean = rpm * (a + b) / 2
                current, power, peak = motor.phase(rpm * a, rpm * b, torque)
                watts += power
                duty = max(duty, peak)
                peak_rpm = max(peak_rpm, abs(rpm) * max(a, b))
                row.update(
                    {f"{side}_rpm": mean, f"{side}_torque_nm": torque, f"{side}_winding_a": current}
                )
            row.update(
                peak_rpm=peak_rpm,
                peak_duty=duty,
                rail_w=watts / load.driver_efficiency,
            )
            yield row
            t += dt


def analyze(config, replay, records, electrical, *, balance=None):
    from electronics import scalar

    source = "explicit"
    if isinstance(config, dict) and config.get("format_version") == 2:
        config = config.copy()
        source = config.pop("inertia_source", None)
        if (type(config["format_version"]) is not int or source != "balance"
                or {"mass_kg", "yaw_radius_m"} & config.keys()):
            raise ValueError("Load format 2 requires balance inertia without explicit mass or radius")
        if not balance or balance.get("missing") != []:
            raise ValueError("Load format 2 needs a complete balance estimate")
        config.update(format_version=1, mass_kg=balance["total_g"] / 1000, yaw_radius_m=balance["yaw_radius_m"])
    load = Load.read(config)
    if not replay.spec["drive"] or not electrical or "power_study" not in electrical:
        raise ValueError("motion-load.json requires differential motion and a regulated supply study")
    supply = electrical["power_study"]
    components = {part: item for item in records["components"] for part in item["parts"]}
    drive = components["left_motor"]
    pack = components["battery"]
    inputs = {
        name: scalar(drive, name)
        for name in ("voltage", "no_load_speed", "no_load_current", "stall_current", "stall_torque")
    }
    inputs.update(capacity_mah=scalar(pack, "capacity"), pack_v=supply["pack_nominal_v"])
    report = {
        "format_version": 1,
        "status": "unresolved",
        "inertia_source": source,
        "assumptions": asdict(load),
        "inputs": inputs,
        "input_units": {
            "stall_torque": "N mm",
            "no_load_speed": "rpm",
            "voltage": "V",
            "no_load_current": "A",
            "stall_current": "A",
            "capacity_mah": "mAh",
            "pack_v": "V",
        },
        "duration_s": replay.end,
        "energy_wh": None,
        "repeat_runtime_h": None,
        "sources": {
            key: records["sources"][key]
            for key in sorted(
                {p["source"] for item in (drive, pack) for p in item["properties"].values() if p}
            )
        },
        "model": "Rest-to-rest ramps preserve each command's distance and duration. "
        "Wheel force = m a/2 ± I alpha/track + signed rolling resistance. "
        "I = mass × yaw radius squared. Duty = rpm/free rpm + torque/stall torque. "
        "Signed winding current = signed free current + torque/stall torque × (stall A - free A). "
        "No recovered braking energy. Pack W = rail W / boost efficiency + nominal V × auxiliary A. "
        "Runtime assumes identical back-to-back cycles and usable nominal battery energy.",
        "limits": "Assumed mass, inertia and resistance. Excludes wheel inertia, slip, marker drag, "
        "voltage sag, PWM ripple, thermal limits and transient current.",
    }
    missing = [key for key, v in inputs.items() if v is None]
    if missing or not supply.get("cases"):
        report["reason"] = "Missing motor or supply evidence: " + (
            ", ".join(missing) or "boost parameters"
        )
        return report, []
    if min(inputs.values()) <= 0 or inputs["stall_current"] <= inputs["no_load_current"]:
        raise ValueError(
            "Expected positive motor and pack ratings, with stall current above free current"
        )
    motor = Motor(
        inputs["voltage"],
        inputs["no_load_speed"],
        inputs["no_load_current"],
        inputs["stall_current"],
        inputs["stall_torque"] / 1000,
    )
    rows = list(intervals(replay, load, motor))
    report.update(
        motor=asdict(motor),
        peak_rpm=max(r["peak_rpm"] for r in rows),
        peak_duty=max(r["peak_duty"] for r in rows),
    )
    if report["peak_duty"] > 1 + 1e-9 or any(r["status"] == "fail" for r in electrical["checks"]):
        report["reason"] = "Requested motion exceeds nominal voltage or electrical checks failed."
        return report, rows
    low, high = supply["typical_efficiency"]
    aux = supply["assumptions"]["auxiliary_a"]
    volts = inputs["pack_v"]
    report.update(auxiliary_a=aux, boost_efficiency=[low, high])
    for row in rows:
        for bound, efficiency in (("min", high), ("max", low)):
            amps = aux + row["rail_w"] / (volts * efficiency)
            row[f"pack_{bound}_a"] = amps
            row[f"energy_{bound}_wh"] = amps * volts * row["duration_s"] / 3600
    energy = [sum(row[f"energy_{b}_wh"] for row in rows) for b in ("min", "max")]
    available = inputs["capacity_mah"] / 1000 * volts * load.usable_fraction
    report.update(status="estimate", energy_wh=energy, usable_wh=available)
    if energy[0] > 0:
        report["repeat_runtime_h"] = [available * replay.end / (3600 * e) for e in reversed(energy)]
    return report, rows


def summary(report):
    yield "## Motion energy estimate"
    yield ""
    yield "[Model and assumptions](energy.json)"
    if report["status"] != "estimate":
        yield report["reason"]
        return
    low, high = report["energy_wh"]
    yield f"- {report['duration_s']:g} s cycle · {low * 1000:.3f}–{high * 1000:.3f} mWh · peak {report['peak_rpm']:.1f} rpm"
    if report["repeat_runtime_h"]:
        short, long = report["repeat_runtime_h"]
        yield f"- Repeated-cycle estimate · {short:.2f}–{long:.2f} h at {report['usable_wh']:.2f} Wh usable"
    yield "- [Wheel torque, speed and current by phase](energy.csv) · [Duty cycle plot](energy.svg)"
    yield ""
    yield "The range varies boost efficiency only. " + report["limits"]


def chart(report, rows):
    """Standalone SVG. Pack bars are phase averages, wheel traces are signed endpoint speeds."""
    seconds = report["duration_s"]
    peak = report["peak_rpm"] or 1
    amps = max(row["pack_max_a"] for row in rows) or 1
    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 940 490" font-family="system-ui, sans-serif" fill="#e7eef3" font-size="13">',
        "<title>Wheel speed and estimated battery current over one cycle</title>",
        '<rect width="940" height="490" fill="#101923" rx="16"/>',
        '<text x="32" y="40" font-size="22" font-weight="600">Motion energy · one cycle</text>',
        '<text x="32" y="76">Wheel speed · rpm</text>',
        '<text x="699" y="76" fill="#ffba58">━━ Left</text>',
        '<text x="806" y="76" fill="#75ddce">┄┄ Right</text>',
        '<text x="32" y="287">Battery current · phase mean in mA</text>',
        '<text x="695" y="287" fill="#93b8eb">Typical efficiency range</text>',
    ]
    for y, value in (
        (100, peak),
        (169, 0),
        (238, -peak),
        (310, 1000 * amps),
        (370, 500 * amps),
        (430, 0),
    ):
        out.append(f'<text x="70" y="{y + 5}" text-anchor="end" fill="#acbdcc">{value:.1f}</text>')
        out.append(f'<path d="M82 {y}H900" stroke="#314051"/>')
    for i in range(9):
        x = 82 + 818 * i / 8
        out.append(f'<text x="{x}" y="462" text-anchor="middle">{seconds * i / 8:.3g} s</text>')
    for row in rows:
        x = 82 + 818 * row["start_s"] / seconds
        width = 818 * row["duration_s"] / seconds
        for side, color, dash in (("left", "#ffba58", "none"), ("right", "#75ddce", "6 4")):
            mean = row[f"{side}_rpm"]
            start, end = {"accelerate": (0, 2 * mean), "brake": (2 * mean, 0)}.get(
                row["phase"], (mean, mean)
            )
            out.append(
                f'<path d="M{x} {169 - 69 * start / peak}L{x + width} {169 - 69 * end / peak}" stroke="{color}" stroke-dasharray="{dash}" stroke-width="3"/>'
            )
        for bound, color in (("max", "#bddbff"), ("min", "#427cb4")):
            height = 120 * row[f"pack_{bound}_a"] / amps
            out.append(
                f'<rect x="{x}" y="{430 - height}" width="{width}" height="{height}" fill="{color}"><title>{row["motion"]} · {row["phase"]} · {bound} {height * amps * 1000 / 120:.1f} mA</title></rect>'
            )
    return "".join(out) + "</svg>"
