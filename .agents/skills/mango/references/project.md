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
  "format_version": 3,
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

- Set `format_version` to 3. Mango reads a plan without it as legacy 0.1.0 data and refuses a newer format instead of guessing. The part IDs `assembly` and `format_version` are reserved.
- Use unique IDs with ASCII letters, numbers, underscores or hyphens. Use a separate part ID for every placed instance. List features in build order, with dependencies on earlier feature IDs only. Parameters are finite numbers.
- For every printed part, add `print_rotation_deg` with rotations about fixed X, Y and Z axes applied in that order. Use `[0, 0, 0]` for a part already oriented for printing. Omit the field on purchased and reference parts. Optional `build_volume_mm` checks that each oriented print fits the available XYZ dimensions. Account for brims and margins yourself. The checks `interference`, `topology` and `bed_*` are reserved.
- Give every requirement at least one check, including at least one `size` check overall. A numeric check takes inclusive `min`, `max` or both. Use tolerances appropriate to the requirement. The kernel allows 0.000001 units of numerical noise.
- `size` measures the bounding box of a part ID or `assembly` along `x`, `y` or `z`. Use two checks for a footprint. `gap` takes `a` and `b` as distinct part IDs and measures closest surface distance in the current pose. Touching is allowed. Solid interference over 0.000001 mm³ fails automatically.
- `mass` estimates total grams. For this check give **each** part either a known or estimated `mass_g` or a positive effective `density_g_cm3` multiplied by STEP volume. Document the assumptions, especially infill. Include unmodeled items separately when discussing total weight.
- `review` requires a concrete `method` for a human check. It remains open. Give actual evidence for any simulations or calculations in the guide. For example, compare required wheel torque to available torque at the target speed, or a minimum wall to the fabrication process limit. State what is still unknown.

## Motion

Add `motion` to the plan when the robot moves. This two-wheel example assumes parameters `track`, `wheel_diameter` = 40 and `counts_per_rev` = 360, and parts `base`, `left_wheel`, `right_wheel`, `left_motor`, `right_motor`, `caster` and `pen`.

```json
{
  "motion": {
    "frame": {"forward": "+y", "origin": "Midpoint of the wheel contacts on the ground"},
    "joints": [
      {"id": "left_axle", "type": "revolute", "parent": "base", "child": "left_wheel", "origin": ["-$track / 2", 0, "$wheel_diameter / 2"], "axis": [1, 0, 0]},
      {"id": "right_axle", "type": "revolute", "parent": "base", "child": "right_wheel", "origin": ["$track / 2", 0, "$wheel_diameter / 2"], "axis": [1, 0, 0]}
    ],
    "actuators": [
      {"id": "left_drive", "part": "left_motor", "joint": "left_axle", "counts_per_rev": "$counts_per_rev", "direction": -1},
      {"id": "right_drive", "part": "right_motor", "joint": "right_axle", "counts_per_rev": "$counts_per_rev", "direction": -1}
    ],
    "drive": {"kind": "differential", "left": "left_axle", "right": "right_axle", "wheel_diameter": "$wheel_diameter", "track": "$track"},
    "contacts": [{"id": "rear", "part": "caster", "at": [0, -40, 0]}],
    "tool": {"part": "pen", "at": [0, 30, 0]},
    "commands": [
      {"start_s": 0, "duration_s": 2, "note": "forward 100 mm", "counts": {"left_drive": 286, "right_drive": 286}}
    ],
    "target": {"requirement": "R3", "tolerance": 2, "path": [[0, 30], [0, 130]]},
    "obstacles": [
      {"id": "wall", "requirement": "R3", "clearance": 5, "box": {"min": [-100, 220, 0], "max": [100, 230, 40]}},
      {"id": "cup", "requirement": "R3", "cylinder": {"at": [150, 80], "radius": 40, "height": 95}}
    ]
  }
}
```

- Units are millimetres, degrees and seconds. +Z is up and the ground is Z = 0. The modeled assembly is the zero pose, and joint angles count from it.
- Any number in `motion` can be a literal or arithmetic over plan parameters with `+ - * /` and parentheses, such as `"-$track / 2"`. Put spaces around a minus sign that follows a parameter name. Use the parameters the model uses, so geometry and motion stay consistent.
- `frame.forward` is `+x`, `-x`, `+y` or `-y`. `frame.origin` says where the origin is.
- `joints` connect part IDs. A part that no joint moves belongs to the base. A `revolute` joint takes `origin`, a point on its axis, and `axis`, a direction. Positive angles follow the right-hand rule. Add `limits_deg` as [low, high] spanning 0, or omit it for continuous rotation. A `fixed` joint attaches a part to a moving part and takes only `parent` and `child`. Each part has at most one parent joint.
- `actuators` map a motor part to a revolute joint. `direction` is 1 if a positive count turns the joint positively about its axis, otherwise -1. In the example, positive counts drive forward. A wheel turning positively about +X rolls toward -Y.
- `drive` describes a differential drive. Its two wheel joints need actuators, horizontal axes on one axle line across the forward direction and origins at the wheel centres. The origins are `track` apart and `wheel_diameter` / 2 above the ground, with `left` on the left. Mango compares each wheel solid with its joint, including diameter, centre and ground contact, and measures the track. These checks allow 0.01 mm.
- `contacts` are other points touching the ground, such as a caster, at Z = 0. `tool` is the point whose path matters, such as a pen tip. Mango checks that each point lies on its part and that the zero pose rests on the ground. Check IDs starting with `motion_` are reserved.
- `commands` run in order. Each one turns the listed actuators by whole encoder `counts`, relative to their current position, at constant speed over `duration_s`. It starts at `start_s`, no earlier than the previous command ends. Driving a distance takes distance × counts_per_rev / (π × wheel_diameter) counts. In a pivot, each wheel rolls the angle in radians × track / 2, in opposite directions.
- `target` is the tool's path in the ground plane, starting from the zero pose. Take it from the requirement, never from the commands. `path` lists [x, y] points and `tolerance` is in millimetres. A repair cannot change it.
- `obstacles` are things in the robot's way, from the request or its surroundings. Each one has an `id`, a `requirement` and either a `box` with `min` and `max` corners or an upright `cylinder` with `at` [x, y], `radius` and `height`. Both stand on or above Z = 0. `clearance` is the gap in millimetres every part must keep, 0 by default, which still forbids contact. A repair cannot move or remove an obstacle.
- Mango replays the commands in every build, in an ideal kinematic model with wheels that never slip. It fails the build when the tool leaves the target's tolerance, misses a point of the path in order or ends away from the last one, when a joint passes its limits, or when a part comes within an obstacle's clearance. It checks the exact solids and refines between samples, so a fast move cannot skip a collision. The `motion_*` results name the first failing time, parts and margin. The replay cannot show slip, motor load, friction or balance, so keep a `review` check for the physical test of each motion requirement.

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

A build creates a new `runs/NNN/` containing `source/`, `assembly.step`, `preview.html`, `BOM.csv`, `review.md` and `report.json`. A plan with motion commands adds `simulation.json`, `trace.csv` and `trajectory.svg` from the replay. Successful builds also export designated print parts as separate `print/*.stl` files centered on the bed at Z = 0. On failure, inspect the report, terminal diagnostics and any partial artifacts. A build issues a candidate only if the project files still match its snapshot when verification ends. Edit project files only. Changes under `runs/` invalidate the candidate.

Only after explicit user approval of the reviewed candidate, substitute its ID in this command.

```sh
uv run "$SKILL/scripts/mango.py" approve "$PROJECT" "$REVIEWED_ID"
```

The runner checks the latest source and artifact hashes and writes `releases/vNNN.zip` once. A newer run, changed files or a failed build require a fresh review.
