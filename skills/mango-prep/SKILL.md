---
name: mango-prep
description: "Prepare a drone/robot project for Mango: build the mango/ input folder (PARTS_DATA.md, intent.txt, later components.json) from the project's README BOM, docs/ and the Robo Inventory, then hand over to the `mango` skill to design and build the printable mount parts. Use when the user says 'prepare mango for this project/drone', 'design mounts with mango', or asks to collect part data for Mango."
---

# mango-prep: collect part data, then design with the `mango` skill

Two stages. **Stage 1 (this skill):** gather and judge the data. **Stage 2 (skill `mango`, upstream, in
~/haito_dev/mango_project/.agents/skills/mango):** you write `plan.json`, `model.py`, `guide.md` yourself and run its build helper.
Stage 2 needs no provider call. The older command `mango-gen` (model call through the opencode provider, about 15 min) is only a fallback.

## Rules
- Never overwrite an existing mango/ file without asking. If it exists, write `*.proposed` next to it and say so.
- Never invent a dimension. Unknown or unpublished: an assumed envelope marked **E** with the reason, or **?**. Each E becomes a named
  plan parameter plus a "verify with calipers" review check.
- Every number has a source (URL, docs/ file, "measured DATE") and a status: **V** vendor, **M** measured by the owner (beats V),
  **E** estimate (scaled from a photo against a known dimension, or assumed), **A** approximate (old notes), **?** unknown.
  Never take a dimension from an unscaled image.
- Say clearly what is verified vs estimated. A passing Mango check means the model matches the numbers, not that the parts fit.
- No secrets in chat. Do not touch the inventory or the project README unless asked.

## One design per project (owner rule, 2026-12-19)
Each project has exactly ONE design, `mango/robots/drone` (or `robots/<name>` for a robot that is not a drone), and every request to fix, update or extend it
is made IN PLACE in that design. Never copy it to a variant (`drone_ah`, `drone_nose`, `drone_v2`...). Never leave extra folders in `robots/`.
- Before editing run `mango-snapshot <design dir> <label>` (source-only restore point, about 200 KB, newest 8 kept). To undo, copy the files back from `.snapshots/`.
- If an edit fails its checks, fix it or restore the snapshot. Do not park half-finished work in a second design.
- If the owner wants to compare two alternatives, say so and ask first; archive the loser in `mango/archive/`, never in `robots/`.
- `mango-gen` and the agent path then always open the same design, so the owner's manual run equals the agent's work.
- Keep `MANGO_KEEP_RUNS` pruning on: runs are build records, not versions (the design history is the snapshots and git).

## Review standard (owner requirement, every project, 2026-12-19)
The printed parts are the deliverable, but the design and its final review must show the WHOLE drone or robot as precise, professional
engineering CAD, never only the printed parts and never placeholder boxes for visible hardware: frame, arms, plates, motors, propellers, batteries,
boards, cameras with lenses, antennas, connectors, fasteners where visible. This is precise engineering, not a children's drawing.
- Prefer vendor STEP/STL when it exists (spend up to about 10 minutes per project looking: vendor product pages, download centres, docs sites;
  record the source and rights in components.json). Otherwise build a detailed, dimensionally faithful reconstruction from vendor drawings,
  photos scaled against a known dimension, and spec tables (fillets, chamfers, holes, lens barrels, fan blades, pouch edges, connectors).
  Say in guide.md which parts are vendor CAD and which are reconstructions, and how reliable each reconstruction is.
- Part ids use these prefixes so the review colours them: pr_ printed mount, fr_ frame plate or arm, al_ aluminium hardware, mo_ motor, pp_ propeller,
  bt_ battery, pcb_ circuit board, op_ lens/sensor/antenna, ref_ reference volume (sight corridors, hidden or wireframe in the review).
- Finish with `mango-review <dir>`: it must render the whole assembly with materials and studio lighting (images saved in the project) and open it in Blender.
  Look at the renders yourself before reporting. If the whole robot does not look credible, the work is not finished.
- If a physical conflict shows up (for example props that overlap each other), do not hide it: model it truthfully where the build allows, flag it in the guide and the report.

## Stage 1: data (about 20 min, mostly vendor lookups)
1. If `mango/` is missing run `mango-init <project root>` (skeletons, never overwrites).
2. Parts list. Trust, in this order: the README "status" notes and the generated "Bill of Materials (from inventory)" section, then the
   inventory (`~/haito_dev/bot_apps/inventory_bot/data/inventory.db`, read-only sqlite, table `items`, `projects` tag names the drone).
   Treat `BOM_and_ASSEMBLY.md` and the old text further down the README as STALE: they describe the original Kakute/devkit build.
   Parts the README plans but the inventory lacks (frame, props...): note them and find the vendor spec.
3. A part found only in `docs/` (in neither README nor inventory): do not use it silently. List it as an open question.
4. Evidence: `docs/` (images with the Read tool, PDFs with pdftotext, or pdftoppm then Read when text is empty), `docs/measurements.md` if present,
   then vendor pages for rows with a link but no numbers. Vendor sites are often client-rendered or moved: look for a manual/docs URL
   (MicoAir: micoair.com/en/docs/...). Rate-limited site: at most 2 tries, then mark the value `?`. A dimension that exists only as a drawing
   image: read the image, otherwise `?`. Prefer vendor over third-party; label third-party values.
   Frames: the vendor series page may describe the older version. Say so ("V1 spec, owner has V2").
5. Write `mango/PARTS_DATA.md`: one row per part with inventory UID, size, mass, mounting, status + source, then "Open questions for the owner".
6. Ask the owner these if not stated anywhere: print material, printer build volume, which printed parts are wanted. Defaults when the owner
   is unreachable: say they are assumed. Known so far: nylon, FDM, no shells or enclosures, mount parts only; 256 mm cube was used before.
7. Write `mango/intent.txt` (plain words, 800 to 1000 words is fine): printed MOUNT PARTS ONLY, material, build volume, coordinate frame
   (origin at the centre of the flight-controller stack, +Z up, +Y forward, +X right), every purchased part with its dimensions, ESTIMATEs as named
   parameters, printed parts wanted (one part ID each, what bolts to what), checks (build volume, gaps, line of sight, GPS distance from power wiring,
   mass, size vs props), assembly order. Purchased parts are placeholder envelopes, not printed parts. intent.txt is Mango's only input
   from this stage, so inline everything: it cannot reference PARTS_DATA.md.

## Stage 2: design (use the `mango` skill)
8. Load skill `mango` and follow it: write `mango/robots/<name>/plan.json`, `model.py`, `guide.md` from intent.txt and PARTS_DATA.md,
   then `components.json` (the part ids now exist). Build with the helper, not the provider:

       ~/haito_dev/mango_project/.venv/bin/python ~/haito_dev/mango_project/.agents/skills/mango/scripts/mango.py build <project>

   (also `status` and `approve`). Repair failures by editing the files and rebuilding; keep acceptance limits, never turn a failed check into a pass.
   Use the same layout as the existing design in 7inch_drone_2_project/mango/robots/mounts as a working example.
9. components.json rules learned the hard way: every `sources[]` entry needs `id, kind, date, note`; vendor sources also `url` and
   `rights` ("Manufacturer specifications, linked only"). Components need `id, name, kind:"purchased", parts:[plan part ids], part_number, revision,
   status:"proposed", properties, mounting, pins:[], notes`. Allowed `properties` keys: size (exactly 3 lengths), diameter, width, length, shaft_diameter,
   mass, voltage (one finite number, use the max), logic_voltage, rated_current, stall_current and similar. Put hole patterns in `notes`. notes is text or null.
10. Stop at review. Report: candidate ID, what is V/M vs E/?, the open questions, and `mango-review <path>` to open it in Blender. Approve only
    when the owner says so.
