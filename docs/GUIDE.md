# Mango user guide

[Quick start](../README.md) · [Project status](PLAN.md)

## Get started

From the repository root, install Mango with [uv](https://docs.astral.sh/uv/). The installation includes Python dependencies, the geometry kernel and the Doodle example.

```sh
uv tool install --python 3.12 .
mango
```

To try it directly from the repo without adding a command to your PATH, run `uv run mango`. For a development install that picks up edits, use `uv tool install --python 3.12 --editable .`.

## Design in the browser

1. Sign in to a supported CLI. Run `mango studio` for a new project or `mango studio --provider codex` to choose a provider. Use `--plain` to print the local link without launching the browser. Keep this link private.
2. Describe the robot and press **Create**. Enter submits and Shift+Enter adds a line. Mango sends the brief, previous design and relevant feedback to the selected provider. Provider sign-in stays with the local CLI.
3. Drag the model to rotate it. Use the same box for changes, such as “Make the base 70 mm wide.” Press **Update**. The previous design remains visible during the build. **Conversation** lists the requests and resulting versions. **Review → History** opens earlier versions.
4. **Stop** pauses work. Use **Resume** to continue, or refresh the page to reconnect. If Mango cannot complete the design, select **Edit** to add a correction. Only the latest version accepts changes.
5. Copy the printed `mango studio --design ID` command to return later. Browser projects live in `~/.mango/studio/designs/ID/project`. The adjacent journal tracks jobs. Existing folders opened with `mango studio PROJECT` remain read-only.

When the newest build fails its checks, Studio keeps the last reviewable version open and offers **See what failed**. When your own request fails, Studio opens the failed run straight away. The failed run is labelled "failed". Review its checks, explore its parts and use **Show the failure** to see where its motion first failed. It cannot be approved. **Back to run NNN** returns to the reviewable version. Changes start from that version, so Studio offers to open it before taking a request. The exception is a correction to the request that just failed: see [Correct a failure](#correct-a-failure). **Review → History** lists failed runs as "Failed · not reviewable". A build that stopped before it made a model shows its error and checks only.

## Correct a failure

When a request fails, open the failed check in **Review → See evidence**, or show the failure in playback, and select **Try correction**. The part the failure names appears above the prompt, with the check, and the prompt holds a proposed change such as “Keep pen within 1 mm of the requested path.” Edit it and press **Correct**. Mango sends the recorded failure with your words and keeps the original checks and limits, so a reply that relaxes a limit is rejected. **Try correction** appears only for the newest failed run of the request still open, and only for a part that the failure names. For anything else, select **Edit** and describe the correction.

In **Conversation**, the new version reads “Corrects CHECK from run NNN”. **Open run NNN** shows the failed run again, and **Compare** shows the part before and after the correction.

## Change one part

Select a part on the model or choose it from **Explore parts**. On the latest version, select **Change this part**. Check the name above the prompt, then type a change like “Make it 70 mm wide.” Clear the name with × to return to a whole-design request. Mango asks the designer to preserve unrelated parts. Review the assembly for other changes.

Choose **Compare** from the part or its entry in **Conversation**. Turn or zoom the part and switch between **Before** and **After**. The camera stays fixed. The comparison uses the previous reviewable version, skipping incomplete builds. Size changes are measured from the 3D preview along the assembly axes. Matching outer dimensions do not rule out other changes, such as a new hole.

![Before and after comparison of a base plate, from 75 to 70 mm wide](part-comparison.png)

## Try Doodle

**No account needed for the demo.** Run `mango demo` or press **Ctrl+D** in the workspace. Doodle is a small drawing robot with two wheels and a marker. The first CAD build may take a minute. The result leads with how closely the pen followed the square and the check that most needs you, with up to three actions. Select **Open 3D**, then drag to orbit, scroll to zoom, or open **Parts** and hide the deck to inspect the motors.

**Try Doodle in your browser** with `mango studio --doodle-jobs`. Open the printed link, then select **Try Doodle**. You can stop the build and resume it later. For an existing project, `mango studio doodle` opens the saved model for review.

**Review** explains what passed and what still needs checking. Choose **Technical details** for individual checks and measurements. **Files** lists downloads. Escape steps back one level. Stop the server with Ctrl+C. Approval stays in the terminal.

Select **Explore parts** and choose **Left wheel**. Open **View tools** and choose **Explode** to see how the wheel fits onto its motor. **Reset view** in the same menu restores the assembly, and **Back** returns to the result.

![Doodle in Studio with the left wheel selected and the assembly exploded](doodle.png)

## Make your own robot

Install and sign in to at least one supported provider CLI. Then run

```sh
mango "Make a small desktop robot that waves a flag when I press a button. Fit it on a 70 mm square base."
```

Use **Ctrl+P** to cycle through installed providers before submitting a prompt. The default is the first available command in the table. Override it with `--provider`, or set `MANGO_PROVIDER` in your shell. Pass `--model` to choose a model supported by that provider. Mango never silently retries on a different provider.

| Provider | Select | Start its sign-in flow |
| --- | --- | --- |
| [Codex](https://developers.openai.com/codex/noninteractive/) | `-p codex` | `mango login codex` |
| [Claude Code](https://code.claude.com/docs/en/headless) | `-p claude` | `mango login claude` |
| [Gemini CLI](https://geminicli.com/docs/cli/headless/) | `-p gemini` | `mango login gemini` |

`mango providers` checks which executables are on PATH. The selected CLI manages its own credentials, account and usage limits. Mango sends the text brief, design instructions and, for revisions or repairs, the existing plan, geometry description, guide and relevant failure details to that CLI. Keep secrets out of those files. A design can use one initial request plus up to two repair requests. Local builds, inspection and approval require no model call.

## Work on a project

Projects are saved under `./robots/` in the directory where you run Mango. Use `-o PATH` to create one at a different location. The workspace shows recent projects from the current directory. In this checkout `robots/` is Git-ignored, so save projects and archives you want to keep separately.

| Action | Example |
| --- | --- |
| List projects | `mango list` |
| See checks, read the guide and inspect the candidate | `mango review doodle` |
| Inspect a saved run in Studio | `mango studio doodle` |
| Open the offline viewer directly | `mango open doodle` |
| Request a change | `mango revise doodle "Fit a 12 mm marker instead."` |
| Rebuild after editing trusted local files | `mango build doodle` |
| Continue an interrupted request | `mango resume doodle` |
| Check whether the candidate still matches the files | `mango status doodle` |
| Archive a specific reviewed candidate | `mango approve doodle CANDIDATE_ID` |
| Drop an unfinished change request | `mango discard doodle` |

A result shows one finding and up to three actions. **Review** lists every check, the files and earlier runs, and is the only place **Approve** appears. An unfinished change shows as **pending** in `list`, `status` and `review`, and approval waits until it is finished or discarded. That way an earlier candidate cannot pass for the change. `review` also lists earlier runs and their IDs. Only one Mango process changes a project at a time. A second one stops with a conflict instead of waiting or overwriting.

In the terminal, **Tab** moves between controls, **Esc** stops work or goes back, **Ctrl+N** returns to the workspace and **Ctrl+Q** quits. A stopped design keeps its project. If the design was saved before interruption, resume starts with the local build. Use `--plain` for a stream of progress lines and an exit code. Redirected output automatically uses this mode.

```sh
mango --plain demo
echo "Design a line-following rover under 100 mm wide" | mango --provider claude
```

## Compare standard components in software

Run `mango drive doodle` after the demo. It compares the exported design with a Pololu 5133 pair and a 2130 driver. **Expect a mismatch** on the original design. The motor exceeds the reserved space and has a different encoder scale. See the [reference study](milestones/M3.2.md) for vendor sources, local STEP reimport and report interpretation. No hardware is needed.

With the two local vendor files described in the study, run `mango --plain demo --cad-dir PATH` to build **Doodle Drive** in a separate project. Run `mango drive doodle-drive` to compare the result. Its 104 mm track and revised commands preserve the same 50 mm square target. The new project contains vendor CAD, including in its snapshots and archives. Keep those local pending rights review.

Open **Wiring** in the generated review to inspect the 16 proposed nets. **Connections** lists individual pins and **Electrical analysis** separates motor current estimates from unresolved supply and load questions. Edit `extras/netlist.json` and run `mango build doodle-drive` to check a GPIO reassignment. The profile is specific to this drivetrain.

For **Doodle Power**, add the [Pololu 4013 STEP model](https://www.pololu.com/product/4013/resources) as `regulator.step` alongside the two drive files. Run `mango --plain demo --cad-dir PATH --power`. The review compares pack current and converter losses at three assumed loads. The underlying inputs and limitations are in the [power study](milestones/M3.2.md#doodle-power).

Open **Motion energy estimate** in the review for wheel speeds and pack current over one square. The [motion study](milestones/M3.2.md#motion-energy) explains the ramped model, editable assumptions and why a repeated-cycle runtime estimate depends heavily on the auxiliary current. Existing projects keep their original inputs.

New powered demos also include [static balance](milestones/M3.2.md#static-balance). Its uncertainty leads the result, so Studio offers **Review balance** to compare the estimated centre of mass against the wheel and glide support triangle. Masses without manufacturer evidence remain estimates.

Use `mango bom doodle-power` to inspect the cost table, or `mango bom doodle-drive --compare doodle-power` to see substitutions and affected checks. Add `--plain` for JSON. New runs with component records include `costs.csv` and `costs.json`. The [pricing guide](milestones/M3.2.md#costs-and-substitutions) explains how to supply your own listings. Prices are dated US estimates. Unpriced components remain visible.

Builds with component records now produce `quantities.csv` for grouped parts, consumables and tools alongside the per-instance `BOM.csv`. Both belong to the candidate. Proposed components stay visibly unverified.

## What Mango checks

1. The provider returns a plan, a [geometry description](../src/mango/geometry.md) and a guide. Mango validates the response and uses a bundled Python model to build the geometry locally. Edit `plan.json` and `extras/geometry.json` to adjust parameters, component placement or features.
2. A separate verifier reads the actual STEP assembly. It checks solid validity, interference, requested dimensions and gaps. Plans can also include a mass estimate and a printer volume. Failed measurements go back for targeted repairs with the original checks held fixed.
   A robot that moves can describe its joints, motors, wheels, ground contacts and tool in a `motion` section (plan format 2). The verifier compares each drive wheel with its declared axle, diameter and track, and checks that the contacts and tool lie on their parts with the robot resting on the ground. The plan also stores the timed motor commands, the target path from the request and any obstacles (plan format 3). Every build replays the commands in an ideal kinematic model and fails when the tool strays from the target, a joint passes its limits or a part comes too close to an obstacle. Collisions are judged on the exact solids, and the replay refines between samples so that a fast move cannot skip one. The run keeps `trajectory.svg`, a `trace.csv` and a `simulation.json` record, all covered by the candidate ID. A repair cannot move the target or the obstacles. In Studio, **Play motion** in Review replays that record: the parts move, the requested path is dashed and the simulated path is solid. Play, pause or drag the timeline. With the timeline focused, the arrow keys move 0.1 s, Shift with an arrow moves one sample, Page Up and Page Down jump between corners and failures, and Esc or **Back** returns to Review. When a motion check fails, **Show the failure** in Review opens playback at the moment it first failed. The parts involved are highlighted, the value is given against its limit and an obstacle it touched is outlined in red. That pose is exact even between saved samples. Playback reads the saved files only. Runs built before playback show the paths without moving parts until they are rebuilt, and runs built before exact failure poses show an interpolated pose, labelled as such.
   Once real parts are chosen, `components.json` records what each part is: part number and revision, size, ratings, pins, mounting, the source of every number and who verified it. It also lists what the CAD leaves out, such as fasteners, wire, adhesive, shims and tools. People keep it, and providers receive it as read-only data. Each build compares the records with the plan and the solids. A part larger than its modeled space, a wheel that differs from the drive's diameter or an encoder that differs from the commands fails the build. Proposed parts, estimates and unknown values stay open in the review.
3. Each build creates a numbered `runs/NNN/` snapshot. `review.md` opens with the same result as the terminal and Studio, then lists every check with the kind of evidence behind it. `preview.html` opens offline on the model with that result and a **Parts** list on request. The folder also includes `source/`, `assembly.step`, `BOM.csv` and `report.json`. Successful builds include oriented STLs in `print/` for designated print parts.
4. After you approve a candidate, Mango rechecks its ID and file hashes and writes `releases/vNNN.zip` once. Edits require a fresh build and review. Physical tests stay open.

Plans, geometry, reports and sessions record a `format_version`. Plans are now format 3, which Mango 0.3.0 and earlier refuse. Format 1 and 2 plans still open unchanged. Mango reads projects made by 0.1.0 as they are. Before first saving one in the current format, it copies the original files to `.mango/legacy/`. A project written by a newer Mango is refused, unchanged, with a request to upgrade. A design request survives interruption at any point. Its validated reply is saved before any project file changes, the remaining repair attempts and original checks carry across restarts, and `mango resume` finishes an interrupted save without another model call.

The CLI accepts text briefs. Geometry uses connected solids assembled from boxes, cylinders, cones and spheres, with rotations, additions and cuts. Printed parts still need slicing and fit checks. The motion replay is ideal. It cannot show wheel slip, motor load or balance, and the CAD checks cannot certify strength, electrical compatibility or real-world behavior. Mango does not order parts, operate hardware or flash firmware.

## Phase 0 skill and custom models

For a sketch, existing CAD, custom build123d features or executable control simulations, use the [Mango skill](../.agents/skills/mango/SKILL.md) directly in your coding agent from this repo. For example, run `codex '$mango Design a palm-sized drawing robot around my 10 mm marker.'`

The skill and CLI share the [project format](../.agents/skills/mango/references/project.md) and verification helper. Review unfamiliar `model.py` files before using `mango build`. They execute as ordinary Python. Revising a custom Python design, including Doodle, creates a separate project based on its brief and plan and preserves the original.

Doodle's demo replays its square in every build. The largest corner error is 0.12 mm in the ideal model, shown in `motion_corners` and `trajectory.svg`. [Doodle’s guide](../examples/doodle/guide.md) explains the counts, and `extras/square.py` checks that the plan sends the counts its controller derives. Traction, balance and marker pressure remain outside this ideal simulation. Doodle's `components.json` proposes its parts from the space the model reserves. Nothing is verified yet, so its purchased parts and the marker stay open in the review until real parts are chosen.

## Development

```sh
uv sync --frozen --python 3.12
uv run --frozen python tools/parallel_tests.py
uv run --no-project --python 3.12 tools/smoke.py
```

`tools/parallel_tests.py` runs the same tests as `python -m unittest discover -s tests`, with one worker per CPU. Most of the suite's time goes into independent CAD builds, so this is two to three times faster. Name modules, classes or tests to run only those, for example `tools/parallel_tests.py test_workflow`.

Tests use disposable workspaces, mock provider responses and real CAD exports. The suite includes terminal controls, cancellation, repair limits, approval integrity and the contents of the built distributions.

`tools/smoke.py` builds the sdist and wheel and rejects missing resources or private files. It installs the wheel outside the checkout with no provider CLI on PATH, then runs the Doodle demo, a deliberate failure, a rebuild and an approval. Every log and a `smoke-report.json` stay in its work folder. Run checks locally while hosted CI is paused to conserve Actions minutes. The [development plan](PLAN.md) describes the milestones. Next come browser-based design jobs and firmware tested in simulation. A cross-platform desktop client follows. Physical development is deferred.
