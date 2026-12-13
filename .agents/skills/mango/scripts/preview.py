"""Bundle the engineering meshes into a portable, offline review page."""

import json
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from build123d import Shape


def write_preview(path: Path, name: str, parts: dict[str, "Shape"], labels: dict[str, str]) -> None:
    """Write an orthographic viewer with all parts in assembly coordinates (mm)."""
    palette = ("#ffab30", "#415454", "#659e91", "#c45a39", "#a8b7bf", "#e5d5b7")
    bounds = [part.bounding_box() for part in parts.values()]
    low = [min(axis) for axis in zip(*(box.min for box in bounds))]
    high = [max(axis) for axis in zip(*(box.max for box in bounds))]
    center = [(a + b) / 2 for a, b in zip(low, high)]
    size = [round(b - a, 3) for a, b in zip(low, high)]
    meshes = []
    for i, (key, part) in enumerate(parts.items()):
        points, faces = part.tessellate(0.1)
        color = palette[i % len(palette)]
        if part.color is not None:
            color = "#" + "".join(f"{round(c * 255):02x}" for c in tuple(part.color)[:3])
        meshes.append(
            {
                "id": key,
                "name": labels.get(key, key),
                "color": color,
                "faces": faces,
                "points": [[round(v - c, 5) for v, c in zip(point, center)] for point in points],
            }
        )

    data = json.dumps(
        {"name": name, "size": size, "meshes": meshes}, separators=(",", ":"), allow_nan=False
    )
    # Prevent names and labels from closing the script element.
    template = Path(__file__).with_suffix(".html").read_text(encoding="utf-8")
    raster = Path(__file__).with_name("raster.js").read_text(encoding="utf-8")
    template = template.replace("__RASTER__", raster)
    path.write_text(template.replace("__MODEL__", data.replace("<", r"\u003c")), encoding="utf-8")
