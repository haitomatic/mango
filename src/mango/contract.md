## Plan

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
