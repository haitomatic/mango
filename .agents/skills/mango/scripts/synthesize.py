"""Run a trusted design in its own process. Only the exported STEP passes to verification."""

import json
import runpy
import sys
from copy import deepcopy
from pathlib import Path

import build123d as cad


def synthesize(source, target):
    plan = json.loads((source / "plan.json").read_text(encoding="utf-8"))
    build = runpy.run_path(str(source / "model.py"))["build"]
    parts = build(plan["parameters"])
    expected = {part["id"] for part in plan["parts"]}
    if not isinstance(parts, dict) or set(parts) != expected:
        raise ValueError(f"build(params) must return a dict with exactly {sorted(expected)}")
    solids = []
    for key, shape in parts.items():
        if not isinstance(shape, cad.Shape) or len(shape.solids()) != 1:
            raise ValueError(f"{key} must be one positioned solid")
        # Only export the physical body. Leftover sketch edges must not affect the bounds.
        # Instances of the same body otherwise share a single STEP label.
        solid = deepcopy(shape.solids()[0])
        solid.label = key
        if shape.color is not None:
            solid.color = shape.color
        solids.append(solid)
    assembly = cad.Compound(children=solids, label="Mango")
    if not cad.export_step(assembly, target):
        raise ValueError("Could not export assembly.step")


if __name__ == "__main__":
    sys.path.append(str(Path.cwd()))  # Allow a design to import helpers under extras/.
    synthesize(Path.cwd(), Path(sys.argv[1]))
