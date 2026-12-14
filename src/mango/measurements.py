"""Validate opt-in measurements independently of the browser and provider."""
import hashlib
import hmac
import json
import math
import re

PREFIX = "extras/mango-reference-"
PATH = re.compile(r"source/extras/mango-reference-[a-f0-9]{64}\.json")


def sign(source, key):
    payload = json.dumps(source, sort_keys=True, allow_nan=False).encode()
    return hmac.digest(key, payload, "sha256").hex()


def inspected(record, key):
    fields = ("kind", "sha256", "bytes", "pixels", "declared_unit", "bounds_mm")
    source = {name: record[name] for name in fields if name in record}
    return {"source": source, "proof": sign(source, key)}


def calibration(data, pixels):
    if not isinstance(data, dict) or set(data) != {"points", "length", "unit"}:
        raise ValueError
    points = data["points"]
    if not isinstance(points, list) or len(points) != 2:
        raise ValueError
    for point in points:
        if not isinstance(point, dict) or set(point) != {"x", "y"} or not all(
                type(v) in (int, float) and 0 <= v <= 1 for v in point.values()):
            raise ValueError
    a, b = points
    span = math.hypot((a["x"] - b["x"]) * pixels[0], (a["y"] - b["y"]) * pixels[1])
    length, unit = data["length"], data["unit"]
    if (span < 1 or unit not in ("mm", "cm", "in") or type(length) not in (int, float)
            or not 0 < length < math.inf):
        raise ValueError
    factor = length * {"mm": 1, "cm": 10, "in": 25.4}[unit] / span
    dimensions = [n * factor for n in pixels]
    if not all(0 < n < math.inf for n in dimensions):
        raise ValueError
    return dimensions


def confirm(item, prompt, key):
    if not isinstance(item, dict) or not {"source", "proof", "line", "meaning"} <= item.keys():
        raise ValueError
    source, proof = item["source"], item["proof"]
    if not isinstance(proof, str) or not proof.isascii() or not hmac.compare_digest(sign(source, key), proof):
        raise ValueError
    meaning, line = item["meaning"], item["line"]
    if (not isinstance(meaning, str) or not 0 < len(meaning) <= 120 or not meaning.strip()
            or not isinstance(line, str) or prompt.split("\n").count(line) != 1):
        raise ValueError
    image = "pixels" in source
    fields = {"source", "proof", "line", "meaning"}
    if image:
        fields.add("calibration")
    if item.keys() != fields:
        raise ValueError
    size = calibration(item["calibration"], source["pixels"]) if image else source["bounds_mm"]
    label = "image span" if image else "outer dimensions"
    prefix = f"{meaning} ({label} "
    if not line.startswith(prefix) or not line.endswith(" mm)."):
        raise ValueError
    parts = line[len(prefix):-5].split(" × ")
    # The composer displays five significant digits. Keep full precision separately.
    if len(parts) != len(size) or any(
            not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?(?:e[+-]?[0-9]+)?", value)
            or not math.isclose(float(value), expected, rel_tol=0.00005)
            for value, expected in zip(parts, size)):
        raise ValueError
    return {k: v for k, v in item.items() if k != "proof"} | {"dimensions_mm": size}


def confirmed(items, prompt, key):
    if not isinstance(items, list) or not 1 <= len(items) <= 8:
        raise ValueError
    records = [confirm(item, prompt, key) for item in items]
    if len({item["line"] for item in records}) != len(records):
        raise ValueError
    return json.dumps(records, sort_keys=True, allow_nan=False)


def document(records, turn):
    data = {"format_version": 1, "turn": turn, "measurements": json.loads(records)}
    text = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    return PREFIX + hashlib.sha256(text.encode()).hexdigest() + ".json", text


def rows(path, data):
    if path != "source/" + PREFIX + hashlib.sha256(data).hexdigest() + ".json":
        raise ValueError("Changed measurement record")
    doc = json.loads(data)
    if doc["format_version"] != 1 or type(doc["turn"]) is not int or not isinstance(doc["measurements"], list):
        raise ValueError("Invalid measurement record")
    result = []
    for item in doc["measurements"]:
        if not isinstance(item["line"], str) or not isinstance(item["source"]["sha256"], str):
            raise ValueError("Invalid reference")
        result.append({"line": item["line"], "turn": doc["turn"], "sha256": item["source"]["sha256"]})
    return result
