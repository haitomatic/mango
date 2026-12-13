"""Reconcile a validated run with dated, single-unit listings. Never fetch live prices."""

import json
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit


def identity(item):
    return item["id"], item["name"], item.get("part_number"), item.get("revision")


def index_prices(book):
    if (
        not isinstance(book, dict)
        or book.keys() != {"format_version", "region", "currency", "quotes"}
        or type(book["format_version"]) is not int
        or book["format_version"] != 1
        or book.get("currency") != "USD"
        or book.get("region") != "US"
        or not isinstance(book.get("quotes"), list)
    ):
        raise ValueError("Expected prices.json format 1 for US listings in USD")
    index = {}
    for quote in book["quotes"]:
        if not isinstance(quote, dict) or not all(
            isinstance(quote.get(k), str) and quote[k].strip()
            for k in ("id", "name", "part_number", "seller", "date", "url")
        ):
            raise ValueError("Each quote needs an ID, name, part number, seller, date and URL")
        allowed = {"id", "name", "part_number", "revision", "seller", "date", "url", "unit_cents"}
        revision = quote.get("revision")
        if quote.keys() - allowed or (revision is not None and not isinstance(revision, str)):
            raise ValueError(f"Unexpected quote fields or revision for {quote['id']}")
        key = identity(quote)
        cents = quote.get("unit_cents")
        link = urlsplit(quote["url"])
        if (
            type(cents) is not int
            or cents < 0
            or link.scheme != "https"
            or not link.hostname
            or link.username is not None
            or any(ch.isspace() or ch in "<>()" for ch in quote["url"])
            or any(ch in quote["seller"] for ch in "[]\\\r\n")
            or key in index
            or date.fromisoformat(quote["date"]).isoformat() != quote["date"]
        ):
            raise ValueError(f"Invalid or duplicate quote for {key[0]}")
        index[key] = quote
    return index


def reconcile(plan, items, book):
    """Use instance counts for CAD parts and keep non-CAD supplies in their original units."""
    quotes = index_prices(book)
    remaining = {part["id"] for part in plan["parts"]}
    lines = []
    for item in items:
        instances = item.get("parts", [])
        for part in instances:
            if part not in remaining:
                raise ValueError(f"Duplicate or unknown CAD instance {part}")
            remaining.remove(part)
        quantity = len(instances) or item.get("quantity", 1 if item["kind"] == "tool" else None)
        unit = "each" if quantity is not None else "as needed"
        if isinstance(quantity, dict):
            quantity, unit = quantity["value"], quantity["unit"]
        quote = quotes.get(identity(item)) if unit == "each" and item["kind"] == "purchased" else None
        lines.append(
            {
                "id": item["id"],
                "name": item["name"],
                "kind": item["kind"],
                "part_number": item.get("part_number"),
                "revision": item.get("revision"),
                "instances": instances,
                "quantity": quantity,
                "unit": unit,
                "quote": quote,
                "extended_cents": quantity * quote["unit_cents"] if quote else None,
            }
        )
    priced = [line["extended_cents"] for line in lines if line["quote"]]
    return {
        "format_version": 1,
        "currency": book["currency"],
        "region": book["region"],
        "lines": lines,
        "known_subtotal_cents": sum(priced) if priced else None,
        "unpriced": [line["id"] for line in lines if not line["quote"]],
        "unlinked_instances": sorted(remaining),
        "basis": "Single-unit listings. Excludes shipping, taxes, discounts and unpriced items. Stock unverified.",
    }


def from_source(source):
    def read(path):
        return json.loads(path.read_text(encoding="utf-8"))

    book = source / "extras" / "prices.json"
    if not book.exists():
        book = Path(__file__).with_name("prices.json")
    return reconcile(
        read(source / "plan.json"), read(source / "components.json")["components"], read(book)
    )


def money(cents):
    return "Unpriced" if cents is None else f"{cents // 100}.{cents % 100:02d}"


def rows(report):
    yield (
        "id",
        "name",
        "kind",
        "instances",
        "quantity",
        "unit",
        "part_number",
        "revision",
        "region",
        "currency",
        "unit_price",
        "extended",
        "seller",
        "date",
        "url",
    )
    for line in report["lines"]:
        q = line["quote"] or {}
        yield (
            line["id"],
            line["name"],
            line["kind"],
            " ".join(line["instances"]),
            line["quantity"],
            line["unit"],
            line["part_number"],
            line["revision"],
            report["region"],
            report["currency"],
            money(q.get("unit_cents")),
            money(line["extended_cents"]),
            q.get("seller"),
            q.get("date"),
            q.get("url"),
        )


def summary(report):
    subtotal = report["known_subtotal_cents"]
    yield "## Cost estimate"
    yield ""
    yield f"**Known subtotal USD {money(subtotal)}**" if subtotal is not None else "**No priced lines**"
    yield ""
    yield report["basis"]
    for line in report["lines"]:
        if q := line["quote"]:
            yield (
                f"- {line['id']} · {line['quantity']} × {money(q['unit_cents'])} = "
                f"{money(line['extended_cents'])} USD · [{q['seller']}]({q['url']}) · {q['date']}"
            )
    if report["unpriced"]:
        yield ""
        yield "Unpriced items include " + ", ".join(report["unpriced"]) + "."
    if report["unlinked_instances"]:
        yield ""
        yield "Missing component records for " + ", ".join(report["unlinked_instances"]) + "."
