# Mango for robot building (Haito fork notes)

Cloned 2026-12-14 from https://github.com/keivalya/mango (v0.3.0, Apache-2.0) into
~/haito_dev/mango_project. Installed as a source checkout: `uv sync --python 3.12`
(.venv 629 MB). Run with `.venv/bin/mango ...`. Not yet run or tested by us.

## Goal
Reuse Mango's "plan.json -> checked parametric CAD -> printable parts + BOM" pipeline for
multi-part robots such as the 7-inch drone (~/haito_dev/7inch_drone_project), and later
add assembly instructions and a simulation-ready model (URDF/MJCF/USD).

## What Mango already gives (from README/contract.md; read, not run)
- plan.json (parts, parameters, requirements, checks, optional motion) + model.py (build123d, v0.11.1)
- Checks: size, gap, mass, review. Exports STEP/STL, BOM (bom.py), ZIP archive.
- Print orientation per part (`print_rotation_deg`), build volume check.
- Wheeled/joint kinematics replay only (no flight physics, no URDF export found yet).
- Component database (components.json) with manufacturer-CAD fingerprints.
- LLM step goes through provider CLIs: codex, claude, gemini (providers.py). Only `claude` is installed here.

## Gaps for the 7-inch drone (to build)
1. Flight/rigid-body: add mass, CoM, inertia per part and a thrust/weight check.
2. Component library: frame, motors, props, FC stack, Jetson carrier (HYAI-319UAV, 88.5x50 mm), gimbal, camera.
   Start from 7inch_drone_project/cad_models/*.stl and real hole patterns.
3. Assembly instructions: ordered steps (parts, fasteners, tools, orientation) generated from the plan.
4. Simulation export: URDF/MJCF/USD from the same plan (links, joints, inertials) for Isaac Sim / PX4 SITL.
5. opencode provider (so it can use this setup instead of claude/codex/gemini).

## Haito additions (2026-12-18)
- Workflow and commands (`mango-gen`, `mango-review` in `scripts/`): see the end of README.md.
- Provider `opencode` (GitHub Copilot models): `-p opencode -m github-copilot/claude-sonnet-5.5`.
  Env: MANGO_OPENCODE_MODEL, MANGO_OPENCODE_VARIANT (default low), MANGO_OPENCODE_MAX_OUTPUT (64000), MANGO_PROVIDER_TIMEOUT (default 300 s; designs need about 1500).
- Run pruning: `MANGO_KEEP_RUNS=N` keeps the newest run, the newest N runs that reached review, runs with a
  release ZIP, and runs the conversation refers to; removes the rest (failed runs). Off by default.
- Skills for opencode (symlinked into ~/.config/opencode/skills): `mango` (upstream, .agents/skills/mango) and `mango-prep` (ours, skills/mango-prep: collect data, then hand over to `mango`). `mango-init` creates the mango/ skeleton in a project.
