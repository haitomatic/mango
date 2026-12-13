## Geometry

Return `geometry` as an object keyed by exactly the placed part IDs in `plan.parts`. Each part has ordered `steps` and optional `color` in `#RRGGBB`. This plate with a through hole uses `plan.parameters.width = 86`.

```json
{
  "base": {
    "color": "#FFAB24",
    "steps": [
      {"shape": "box", "size": ["$width", 65, 3], "corner_radius": 4, "at": [0, 0, 1.5]},
      {"op": "cut", "shape": "cylinder", "radius": 2, "height": 5, "at": [20, 0, 1.5]}
    ]
  }
}
```

- Each step creates one centered primitive. Use `box` with `size` [X, Y, Z] and optional XY `corner_radius` below half the shorter XY side, `cylinder` with `radius` and `height`, `sphere` with `radius`, or `cone` with `bottom_radius`, `top_radius` and `height`. Cylinders and cones point along +Z. Cone radii must differ and one may be zero.
- Optional `rotate` [X, Y, Z] applies degrees about fixed axes in order, then `at` [X, Y, Z] places the center in assembly coordinates (mm). Both default to [0, 0, 0]. Rotate a wheel [0, 90, 0] to align the axle with X.
- Each number can be a literal, `"$name"` or `"-$name"` referring to a numeric plan parameter. Precompute any arithmetic. Use positive dimensions, absolute values up to 100000.
- `op` is `add` (default) or `cut`. Begin with an add. Keep each part a single connected solid at every step. Extend cuts through the material. Model clearances between parts. Limit the assembly to 64 parts and 256 steps total.
