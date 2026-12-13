# Project contract

Each project contains four editable files. Put any additional inputs, simulations, drawings or firmware in `extras/`. The runner snapshots these files at each build. Keep secrets, caches, symlinks and unrelated material out of the project. Mango keeps its lock and any retained legacy files in `.mango/`, which is never a design input.

| File | Contents |
| --- | --- |
| `intent.txt` | Original prompt and subsequent design changes |
| `plan.json` | Requirements, parts, interfaces, feature dependencies and checks |
| `model.py` | Trusted Python defining `build(params)`, returning a dictionary of placed solids |
| `guide.md` | Build instructions, calculations, test evidence, open decisions and limitations |

## Plan format

Here is a one-part example for a robot base. Expand it for the robot at hand. Use UTF-8, millimetres, grams and a consistent right-handed XYZ frame. Document the origin and any other units.

```json
{
  "format_version": 1,
  "name": "Rover base",
  "build_volume_mm": [140, 140, 100],
  "assumptions": ["The printer has a 140 mm square bed."],
  "requirements": [
    {"id": "R1", "text": "The base must be at most 90 mm wide."},
    {"id": "R2", "text": "The base must sit flat on its mounting surface."}
  ],
  "parameters": {"width": 86, "depth": 72, "thickness": 3},
  "parts": [
    {"id": "base", "name": "Base plate", "material": "PLA", "process": "FDM, flat", "print_rotation_deg": [0, 0, 0]}
  ],
  "interfaces": ["The underside is the mounting datum at Z = 0."],
  "features": [
    {"id": "plate", "depends_on": [], "operation": "Extrude the base outline upward."}
  ],
  "checks": [
    {"id": "width", "requirement": "R1", "kind": "size", "part": "assembly", "axis": "x", "max": 90},
    {"id": "flat", "requirement": "R2", "kind": "review", "method": "Check the finished plate for rocking on the actual mount."}
  ]
}
```

- Set `format_version` to 1. Mango reads a plan without it as legacy 0.1.0 data and refuses a newer format instead of guessing. The part IDs `assembly` and `format_version` are reserved.
- Use unique IDs with ASCII letters, numbers, underscores or hyphens. Use a separate part ID for every placed instance. List features in build order, with dependencies on earlier feature IDs only. Parameters are finite numbers.
- For every printed part, add `print_rotation_deg` with rotations about fixed X, Y and Z axes applied in that order. Use `[0, 0, 0]` for a part already oriented for printing. Omit the field on purchased and reference parts. Optional `build_volume_mm` checks that each oriented print fits the available XYZ dimensions. Account for brims and margins yourself. The checks `interference`, `topology` and `bed_*` are reserved.
- Give every requirement at least one check, including at least one `size` check overall. A numeric check takes inclusive `min`, `max` or both. Use tolerances appropriate to the requirement. The kernel allows 0.000001 units of numerical noise.
- `size` measures the bounding box of a part ID or `assembly` along `x`, `y` or `z`. Use two checks for a footprint. `gap` takes `a` and `b` as distinct part IDs and measures closest surface distance in the current pose. Touching is allowed. Solid interference over 0.000001 mm³ fails automatically.
- `mass` estimates total grams. For this check give **each** part either a known or estimated `mass_g` or a positive effective `density_g_cm3` multiplied by STEP volume. Document the assumptions, especially infill. Include unmodeled items separately when discussing total weight.
- `review` requires a concrete `method` for a human check. It remains open. Give actual evidence for any simulations or calculations in the guide. For example, compare required wheel torque to available torque at the target speed, or a minimum wall to the fabrication process limit. State what is still unknown.

## Geometry

```python
from build123d import Box, Pos

def build(params):
    h = params["thickness"]
    plate = Pos(0, 0, h / 2) * Box(params["width"], params["depth"], h)
    return {"base": plate}
```

Return one valid solid per part ID, in assembly coordinates. Set shape colors for the preview if useful. The runner assigns labels, exports a named STEP assembly and independently reloads it. Use `Path(__file__).parent / "extras"` for local supporting data. Resolve all geometry in memory, without writing files or accessing devices. Check any existing code before running it. The subprocess executes ordinary Python with the user's permissions.

## Local workflow

Use `SKILL` for the absolute directory containing this SKILL.md and `PROJECT` for the editable project. With `uv`, the inline dependency pin installs build123d into a cached environment. Alternatively run the script with Python 3.11–3.13 and build123d 0.11.1 in an isolated environment.

```sh
uv run "$SKILL/scripts/mango.py" build "$PROJECT"
uv run "$SKILL/scripts/mango.py" status "$PROJECT"
```

The helper holds `.mango/lock` while it builds or approves. A second writer stops at once with a conflict, and the operating system releases the lock if a process dies. A plan or report from a newer Mango is refused before anything is written.

A build creates a new `runs/NNN/` containing `source/`, `assembly.step`, `preview.html`, `BOM.csv`, `review.md` and `report.json`. Successful builds also export designated print parts as separate `print/*.stl` files centered on the bed at Z = 0. On failure, inspect the report, terminal diagnostics and any partial artifacts. A build issues a candidate only if the project files still match its snapshot when verification ends. Edit project files only. Changes under `runs/` invalidate the candidate.

Only after explicit user approval of the reviewed candidate, substitute its ID in this command.

```sh
uv run "$SKILL/scripts/mango.py" approve "$PROJECT" "$REVIEWED_ID"
```

The runner checks the latest source and artifact hashes and writes `releases/vNNN.zip` once. A newer run, changed files or a failed build require a fresh review.
