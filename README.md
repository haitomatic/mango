<h1 align="center"><img src="docs/logo.svg" alt="" width="40" height="40" align="absmiddle"> Mango</h1>

<p align="center"><strong>Describe a robot. Build it.</strong></p>

<p align="center">
Mango turns a plain-language idea into a 3D robot design, checks that the parts fit and that it moves the way you asked, and gives you the files to build it.
</p>

<p align="center">
<a href="#install">Install</a> · <a href="#try-it">Try it</a> · <a href="docs/GUIDE.md">User guide</a>
</p>

![Mango asking “What should we build?” with a two-wheel robot above the prompt](docs/studio-start.png)

Mango runs on your own computer, on macOS or Linux.

## Install

1. Install [uv](https://docs.astral.sh/uv/), which installs Python apps:

   ```sh
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```

2. Install Mango:

   ```sh
   uv tool install --python 3.12 git+https://github.com/keivalya/mango
   ```

   This downloads about 500 MB, mostly the 3D modelling engine. If your terminal then says `mango: command not found`, open a new terminal window or run `uv tool update-shell`.

## Try it

```sh
mango studio
```

Mango opens in your browser. Choose **Try Doodle**, a small robot that draws a square. You don't need an account.

1. Wait for the first build, which takes about a minute. Then drag the robot to look around.
2. Open **Review → Play motion** to watch it draw.
3. Pause anywhere to see how far the marker is from the square it was asked to draw.

![Doodle at the third corner of its square, with the marker 0.08 mm from the requested path](docs/studio-path.png)

To stop, press **Ctrl+C** in the terminal. To come back later, use the `Reopen with` command Mango printed when it started.

## Design your own robot

Mango drafts designs with an AI coding assistant you already use: Codex, Claude Code or Gemini CLI. Install one and [sign in](docs/GUIDE.md#make-your-own-robot), then run `mango studio` and describe your robot:

> Make a two-wheel drawing robot with a pen at the center.

Ask for changes in the same box:

> Make the base 80 mm wide. Keep the pen centered.

Your request and the design files go to the assistant you chose. Building, checking and saving happen on your computer.

## What you get

Every version of a design is saved with:

- a 3D model, and printable parts for 3D printing
- a parts list
- for a robot that moves, a replay of its motion measured against what you asked for
- every check, with what passed and what still needs a person to look at it

When a version looks right, open **Review → Approve design** to save it as a ZIP.

Mango checks designs on a computer only. Test real parts before you rely on them. Mango never orders parts or controls hardware.

## Learn more

The [user guide](docs/GUIDE.md) covers the terminal commands, swapping motors and driver boards, running the robot's controller in simulation and generating its firmware.

Update Mango with `uv tool upgrade mango-robotics`. Remove it with `uv tool uninstall mango-robotics`.

## Contribute

```sh
git clone https://github.com/keivalya/mango
cd mango
uv sync --python 3.12
uv run python tools/parallel_tests.py
```

## License

Mango is released under the [Apache License 2.0](LICENSE).

---

## Haito fork: drone mount workflow

This fork (`haitomatic/mango`, branch `haitomatic_main`) adds an `opencode` provider (GitHub Copilot models),
optional run pruning and two helper commands. Details and settings: [`HAITO_NOTES.md`](HAITO_NOTES.md).
Commands live in `scripts/` and are linked into `~/.local/bin`.

Below, `D` is a drone's project root, for example `~/haito_dev/7inch_drone_2_project`. Steps marked *(model)*
call Copilot and take about 15 minutes. Everything else is local and fast.

**A. Record what you have**
1. Update the part in the inventory app and tag it with the drone (`7inch_drone_2`).
2. Run `python3 ~/haito_dev/bot_apps/inventory_bot/scripts/drone_readme_bom.py`. It rewrites only the
   "Bill of Materials (from inventory)" section of the three drone READMEs.
3. Edit the README status text by hand for what the inventory cannot hold (which flight controller, which compute module).

**B. Part data (decides the quality)**
4. Collect real dimensions in `D/mango/PARTS_DATA.md`: size, mass, hole patterns, each marked V (vendor), E (estimate),
   A (approximate) or ? (unknown). Mango cannot look these up. Guesses are the weakest part of the result.
5. Write `D/mango/intent.txt`: coordinate frame, parts and dimensions, the printed parts wanted, print material, the checks.
   Mark every uncertain value as an estimate.
6. Optional: put `D/mango/components.json` (part records with sources) next to it. `mango-gen` copies it into the design.

**One design per project.** The design is `mango/robots/drone`, edited in place (restore points: `mango-snapshot`, others go to `mango/archive/`). `mango-gen` therefore always opens the same design the agent built.

**C + D. Design, build, review.** Two ways. Prefer the first.

*1. Agent path (skill `mango`, upstream `.agents/skills/mango`, installed in opencode):* the coding agent writes `plan.json`,
`model.py`, `guide.md` and `components.json` itself and builds with the local helper
(`.venv/bin/python .agents/skills/mango/scripts/mango.py build <project>`). No provider call, real file access, repairs in place.
With the haitomatic agent (from any folder) say: **"prepare mango for 5inch"** or give a project dir. Its agent file maps short names to dirs and sets the rules. Any other opencode session in the project root can use the same skills. The `mango-prep` skill (this repo, `skills/mango-prep`)
first collects the data (stage 1: `mango-init`, `PARTS_DATA.md`, `intent.txt`), then hands over to the `mango` skill (stage 2).
Open the result with `mango-review`.

*2. Provider path (fallback):* `mango-gen`, run from `D`.

    cd D
    mango-gen                      # design or rebuild, then open Blender

- No `mango/robots/mounts/` yet: a new design from `intent.txt` *(model, about 15 min)*, then build, then Blender.
- It already exists: rebuild only (no model, fast), then Blender.
- `mango-gen --revise "make the plate 4 mm thick"` changes the existing design with the model first.
- Options: `--name NAME` (design folder, default `mounts`), `--no-open` (skip Blender), `--dry-run` (print what it would do).
- Defaults it sets: `MANGO_PROVIDER_TIMEOUT=1500`, `MANGO_KEEP_RUNS=2`, model `github-copilot/claude-sonnet-5.5`
  (override with `MANGO_OPENCODE_MODEL`).

`mango-review [PATH]` (rebuilds without a model call, then renders and opens the whole robot):
- exports every part of `assembly.step`, builds a studio scene in Blender (materials by part-id prefix: `pr_` printed in orange, `fr_` carbon fibre
  with twill weave, `al_` aluminium, `mo_` motors, `pp_` propellers, `bt_` batteries, `pcb_` green boards, `op_` lenses, `ref_` reference volumes hidden),
  renders hero, rear, top, front, side and belly views with Cycles, saves them with `drone_review.blend` in `PATH/review/` (overwritten each run),
  then opens the scene in Blender. Options: `--quality fast|final` (default final, 1920 px), `--views hero,top,...`, `--no-render`, `--no-open`, `--no-build`.
- Review standard (every project): the review shows the WHOLE drone/robot as precise CAD, not only the printed parts and never placeholder boxes
  for visible hardware. Vendor STEP where it exists, detailed reconstruction otherwise. See `skills/mango-prep/SKILL.md`.
- Note: this Blender build has no denoiser, so renders are sampled longer instead.

**E. Print**
7. Read `runs/<latest>/review.md`. Its manual checks are the to-do list. Measure the real parts, fix the estimated
   parameters in `plan.json`, run `mango-review` again.
8. `mango approve robots/NAME CANDIDATE_ID` writes a release ZIP under `releases/`. Print from its STLs.
   Print one part first as a test fit.

Status: provider path tested end to end on 7-inch #2 (new design, rebuild, Blender); `--revise` untested. Agent path: stage 1 (`mango-prep`) tested on a sandbox copy of 7-inch #2 by a fresh agent; the helper build tested on the existing design (same 37 checks); a full stage 2 run from scratch is not tested yet.
Passing checks mean the model matches the numbers it was given, not that the parts fit the real drone.
