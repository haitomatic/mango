"""Regenerate legacy-0.1.0.zip: a project made by Mango 0.1.0 from a recorded provider reply.

The fixture must come from the released code, never from the current tree. Check out the 0.1.0
source (its geometry.py has sha256 acd8adb0…ba6d), then run from this repository:

    uv run --frozen python tests/fixtures/make_legacy.py OLD_CHECKOUT OUTPUT_FOLDER

and zip OUTPUT_FOLDER/plate with sorted entries. Tests extract the zip, so no runs/ folder or
session file sits loose in the source distribution.
"""
import asyncio, json, sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, sys.argv[1] + "/src")
import mango
assert str(mango.SKILL).startswith(sys.argv[1]), mango.SKILL
from mango import workflow

reply = {
    "plan": {
        "name": "Sensor post",
        "build_volume_mm": [120, 120, 60],
        "assumptions": ["The post is a sizing envelope for a purchased sensor."],
        "requirements": [
            {"id": "R1", "text": "Keep the base at most 80 mm wide."},
            {"id": "R2", "text": "Leave room around the sensor post."},
        ],
        "parameters": {"width": 75, "depth": 50, "thickness": 4, "post": 12, "height": 30},
        "parts": [
            {"id": "base", "name": "Base plate", "material": "PLA", "process": "FDM, flat",
             "print_rotation_deg": [0, 0, 0], "density_g_cm3": 0.9},
            {"id": "sensor", "name": "Sensor envelope", "material": "Electronics",
             "process": "Buy, check envelope", "mass_g": 9},
        ],
        "interfaces": ["The sensor stands on its own bracket 1 mm above the plate."],
        "features": [
            {"id": "plate", "depends_on": [], "operation": "Extrude the plate with a cable hole."},
            {"id": "mount", "depends_on": ["plate"], "operation": "Place the sensor envelope."},
        ],
        "checks": [
            {"id": "width", "requirement": "R1", "kind": "size", "part": "assembly", "axis": "x", "max": 80},
            {"id": "clearance", "requirement": "R2", "kind": "gap", "a": "base", "b": "sensor", "min": 0.5},
            {"id": "weight", "requirement": "R1", "kind": "mass", "max": 60},
        ],
    },
    "geometry": {
        "base": {"color": "#FFAB24", "steps": [
            {"shape": "box", "size": ["$width", "$depth", "$thickness"], "corner_radius": 3, "at": [0, 0, 2]},
            {"op": "cut", "shape": "cylinder", "radius": 3, "height": 6, "at": [25, 0, 2]},
        ]},
        "sensor": {"color": "#516584", "steps": [
            {"shape": "cylinder", "radius": 6, "height": "$height", "at": [0, 0, 20]},
        ]},
    },
    "guide": "Print the plate flat. Stand the sensor on its bracket 1 mm above the plate.",
}

async def main(root):
    with patch.object(workflow.providers, "installed", return_value=["codex"]), \
         patch.object(workflow.providers, "generate", return_value=json.dumps(reply)):
        project = workflow.begin("Design a small plate that holds a sensor post.", "codex", destination=root / "plate")
        result = await workflow.resume(project, emit=print)
    print("STATUS", result.status, result.candidate)

asyncio.run(main(Path(sys.argv[2])))
