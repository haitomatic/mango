"""Single boost stage with a direct auxiliary branch. SI units, no hardware I/O."""

from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class Boost:
    output_v: float
    tolerance_v: float
    efficiency: tuple[float, float]

    def envelope(self, input_range, load_a, direct_a):
        """Low/high corners at a fixed load. Efficiency bounds are typical, not guaranteed."""
        low, high = input_range
        best, worst = self.efficiency[1], self.efficiency[0]
        if not (
            0 < low <= high
            and 0 < worst <= best <= 1
            and 0 <= self.tolerance_v < self.output_v
            and load_a >= 0
            and direct_a >= 0
        ):
            raise ValueError("Invalid boost stage, input range or load")
        output = (self.output_v - self.tolerance_v, self.output_v + self.tolerance_v)
        corners = zip(output, (best, worst), (high, low))
        losses, inputs = [], []
        for volts, efficiency, supply in corners:
            watts = volts * load_a
            losses.append(round(watts / efficiency - watts, 6))
            inputs.append(round(watts / efficiency / supply, 6))
        return {
            "rail_a": round(load_a, 6),
            "conversion_loss_w": losses,
            "converter_input_a": inputs,
            "pack_a": [round(i + direct_a, 6) for i in inputs],
        }


def study(scenario, pack_v, output, free, stall, limit):
    """Evaluate a sensitivity sweep, independent of the drawing robot's CAD and net names."""
    if not isinstance(scenario, dict) or set(scenario) != {
        "low_v",
        "high_v",
        "load_fraction",
        "auxiliary_a",
    }:
        raise ValueError("Expected low_v, high_v, load_fraction and auxiliary_a in scenario")
    if not all(type(v) in (float, int) and isfinite(v) for v in scenario.values()):
        raise ValueError("Power scenario values must be finite numbers")
    low, high = scenario["low_v"], scenario["high_v"]
    fraction, direct = scenario["load_fraction"], scenario["auxiliary_a"]
    if not (0 < low <= high and 0 <= fraction <= 1 and direct >= 0):
        raise ValueError("Invalid pack voltage sweep, load fraction or auxiliary current")
    if pack_v is not None and not low <= pack_v <= high:
        raise ValueError("Pack voltage sweep must contain nominal battery voltage")
    report = {
        "assumptions": scenario,
        "pack_nominal_v": pack_v,
        "pack_rating_a": limit,
        "cases": {},
        "model": "Constant current. Partial load interpolates no-load to stall current. "
        "Pack A = rail V × rail A / efficiency / pack V + auxiliary A. "
        "Loss W = rail V × rail A × (1/efficiency - 1). "
        "Bounds omit driver losses, battery sag, startup and thermal derating.",
    }
    if output is None:
        return report
    report["rail_v"] = [round(output.output_v + sign * output.tolerance_v, 6) for sign in (-1, 1)]
    report["typical_efficiency"] = list(output.efficiency)
    if None in (free, stall, pack_v):
        return report
    if not 0 <= free <= stall:
        raise ValueError("Expected no-load current at or below stall current")
    for key, amps in (
        ("no_load", free),
        ("partial_load", free + fraction * (stall - free)),
        ("stall", stall),
    ):
        report["cases"][key] = output.envelope((low, high), amps, direct)
    return report


def summary(report):
    """Render the same cases as the machine-readable report."""
    scenario = report["assumptions"]
    lines = [
        "## Power scenarios",
        "",
        (
            f"Assumed pack range {scenario['low_v']:g}–{scenario['high_v']:g} V, "
            f"direct load {scenario['auxiliary_a']:g} A and "
            f"{scenario['load_fraction']:.0%} of the span from free-running to stall current."
        ),
        "",
    ]
    if not report["cases"]:
        return lines + ["Missing ratings prevent a numerical estimate."]
    lines.extend(
        [
            "| Scenario | Motor rail (A) | Pack estimate (A) | Converter loss (W) |",
            "| --- | ---: | ---: | ---: |",
        ]
    )
    for name, case in report["cases"].items():
        low, high = case["pack_a"]
        best, worst = case["conversion_loss_w"]
        lines.append(
            f"| {name.replace('_', ' ').capitalize()} | {case['rail_a']:.2f} "
            f"| {low:.3f}–{high:.3f} | {best:.3f}–{worst:.3f} |"
        )
    return lines + [
        "",
        "These estimates use typical efficiency. Actual loaded current is unknown.",
        "",
        report["model"],
    ]
