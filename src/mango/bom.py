"""Read-only comparison of checked project snapshots. No CAD or provider execution."""

import json

from . import runner, skill_module


def inspect(project):
    state = runner.snapshot(project)
    if state.pending or not state.candidate:
        raise ValueError(state.error or "Finish a valid build before reviewing costs.")
    source = state.run / "source"
    if not (source / "components.json").is_file():
        raise ValueError("This build has no components.json. Add component records and rebuild.")
    artifact = state.run / "costs.json"
    if artifact.is_file():
        report = json.loads(artifact.read_text(encoding="utf-8"))
        if report["format_version"] != 1:
            raise ValueError("Unsupported costs.json version")
        origin = "candidate"
    else:
        # Reprice legacy runs in memory. Never change the reviewed manifest.
        report = skill_module("costing").from_source(source)
        origin = "reconstructed"
    return {**report, "candidate": state.candidate, "pricing": origin}


def impact(key):
    if key == "drive_motor":
        return [
            "mounting",
            "netlist",
            "power",
            "encoder scale",
            "firmware",
            "simulation",
            "render",
            "BOM",
        ]
    if key in {"controller", "motor_driver", "battery_pack", "boost"}:
        return ["mounting", "netlist", "power", "firmware", "simulation", "render", "BOM"]
    return ["fit", "quantities", "BOM"]


def compare(before, after):
    if (before["currency"], before["region"]) != (after["currency"], after["region"]):
        raise ValueError("Compare estimates in the same currency and region")
    old, new = ({row["id"]: row for row in report["lines"]} for report in (before, after))
    changes = []
    for key in sorted(old.keys() | new.keys()):
        a, b = old.get(key), new.get(key)
        if a == b:
            continue
        if a is None or b is None:
            change = "added" if a is None else "removed"
        elif any(a[field] != b[field] for field in ("name", "kind", "part_number", "revision")):
            change = "substituted"
        elif any(a[field] != b[field] for field in ("quantity", "unit", "instances")):
            change = "quantity_or_instances"
        else:
            change = "quote"
        start = a["extended_cents"] if a else 0
        end = b["extended_cents"] if b else 0
        changes.append(
            {
                "id": key,
                "change": change,
                "before": a,
                "after": b,
                "delta_cents": end - start if None not in (start, end) else None,
                "recheck": ["BOM"] if change == "quote" else impact(key),
            }
        )
    summary = ("candidate", "pricing", "known_subtotal_cents", "unpriced", "unlinked_instances")
    start, end = before["known_subtotal_cents"], after["known_subtotal_cents"]
    return {
        "format_version": 1,
        "currency": before["currency"],
        "region": before["region"],
        "before": {k: before[k] for k in summary},
        "after": {k: after[k] for k in summary},
        "known_subtotal_delta_cents": end - start if None not in (start, end) else None,
        "changes": changes,
        "basis": "Differences in priced coverage are included. Unknown replacement costs remain null.",
    }


def display(report, console):
    """Print the human view. Pipes and --plain receive the original JSON."""
    from rich.table import Table
    from rich.text import Text

    money = skill_module("costing").money
    table = Table(header_style="bold #ffb32c", border_style="grey46", show_lines=False)

    def subtotal(data):
        amount = data["known_subtotal_cents"]
        price = f"USD {money(amount)}" if amount is not None else "No priced lines"
        return f"{price} · {len(data['unpriced'])} unpriced · {len(data['unlinked_instances'])} unlinked"

    def describe(row):
        if not row:
            return "—"
        amount = row["quantity"]
        count = "as needed" if amount is None else f"{amount} {row['unit']}"
        suffix = ""
        if "changes" in report:
            amount = row["extended_cents"]
            suffix = " · unpriced" if amount is None else f" · USD {money(amount)}"
        return f"{row['name']} · {count}{suffix}"

    if "changes" in report:
        before, after = report["before"], report["after"]
        for label in ("Change", "Before", "After", "Recheck"):
            table.add_column(label)
        for change in report["changes"]:
            table.add_row(
                Text(change["change"].replace("_", " ")),
                Text(describe(change["before"])),
                Text(describe(change["after"])),
                Text(", ".join(change["recheck"])),
            )
        console.print(table if report["changes"] else "No BOM changes")
        for label, data in (("Before", before), ("After", after)):
            console.print(Text(f"{label} · {data['candidate']} · {data['pricing']} · {subtotal(data)}"))
    else:
        for label in ("Component", "Part number", "Seller", "Date", "USD"):
            table.add_column(label, justify="right" if label == "USD" else "left")
        for row in report["lines"]:
            quote = row["quote"] or {}
            table.add_row(
                Text(describe(row)),
                Text(row["part_number"] or "—"),
                Text(quote.get("seller", "—")),
                Text(quote.get("date", "—")),
                money(row["extended_cents"]),
            )
        console.print(table)
        console.print(Text(f"Known subtotal · {subtotal(report)}", style="bold"))
        console.print(Text(f"{report['candidate']} · {report['pricing']} pricing"))
    console.print(Text(report["basis"], style="dim"))
