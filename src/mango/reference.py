"""Inspect a local design reference without adding it to a project or prompt."""
import hashlib
import io
import json
import math
import re
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageOps

MAX_BYTES = 64 * 1024 * 1024
MAX_PIXELS = 24_000_000


def scale(width, pixels):
    match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*(mm|cm|in)", width.strip().lower())
    if not match:
        raise ValueError("Give the full image width with units, for example --width 120mm.")
    value, unit = match.groups()
    mm = float(value) * {"mm": 1, "cm": 10, "in": 25.4}[unit]
    if not math.isfinite(mm) or mm / pixels <= 0:
        raise ValueError("The width must be a positive, finite length.")
    return {"axis": "width", "value": value, "unit": unit, "width_mm": mm, "mm_per_pixel": mm / pixels}


def image_size(data, kind):
    try:
        with Image.open(io.BytesIO(data), formats=[kind]) as image:
            if image.width * image.height > MAX_PIXELS:
                raise ValueError("Reduce the image to 24 megapixels or less.")
            if getattr(image, "is_animated", False):
                raise ValueError("Choose a single still image.")
            image.verify()
        with Image.open(io.BytesIO(data), formats=[kind]) as image:
            ImageOps.exif_transpose(image, in_place=True)
            return image.size
    except (Image.DecompressionBombError, OSError, SyntaxError) as exc:
        raise ValueError("Unable to read the image. Check its contents and extension.") from exc


def step_dimensions(data):
    # Isolate native parsing, its console diagnostics and its global unit settings.
    try:
        worker = subprocess.run([sys.executable, "-m", "mango.reference_step"], input=data,
                                capture_output=True, timeout=45)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("STEP import timed out. Try a smaller assembly.") from exc
    if worker.returncode or not worker.stdout.strip():
        raise ValueError("Choose a valid STEP model with a single declared length unit.")
    return json.loads(worker.stdout.strip().splitlines()[-1])


def inspect(path: Path, *, width=None, meaning=None):
    if path.is_symlink() or not path.is_file():
        raise ValueError("Choose a local file, not a link or directory.")
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    return inspect_bytes(data, path.suffix, width=width, meaning=meaning)


def inspect_bytes(data, suffix, *, width=None, meaning=None):
    """Use the same immutable bytes for validation, measurement and hashing."""
    kind = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".stp": "STEP", ".step": "STEP"}.get(
        suffix.lower())
    if not kind:
        raise ValueError("Choose a PNG, JPEG or STEP file.")
    if meaning is not None and not meaning.strip():
        raise ValueError("Describe what the reference represents.")
    if len(data) > MAX_BYTES:
        raise ValueError("Choose a file no larger than 64 MiB.")
    record = {
        "format_version": 1, "kind": kind, "sha256": hashlib.sha256(data).hexdigest(),
        "bytes": len(data), "sharing": "local", "interpretation": meaning.strip() if meaning else None,
    }
    if kind == "STEP":
        if width is not None:
            raise ValueError("STEP uses its own units. Leave out --width.")
        record.update(step_dimensions(data))
    else:
        x, y = image_size(data, kind)
        record["pixels"] = [x, y]
        record["scale"] = scale(width, x) if width is not None else None
        if width is None:
            record["question"] = "How wide is the entire image in real life? Add --width with units."
    if "question" not in record and not meaning:
        record["question"] = "What does this reference represent? Add --meaning to confirm."
    record["status"] = "pending" if "question" in record else "confirmed"
    return record


def describe(record):
    if record["kind"] == "STEP":
        dims = " × ".join(f"{v:.6g}" for v in record["bounds_mm"])
        return f"STEP  ·  {dims} mm  ·  outer dimensions"
    x, y = record["pixels"]
    size = f"{x} × {y} px"
    if record["scale"]:
        size += f"  ·  {record['scale']['width_mm']:.6g} mm wide"
    return f"{record['kind']}  ·  {size}"
