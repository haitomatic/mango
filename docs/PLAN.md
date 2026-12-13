# Mango development plan and engineering handoff

**Handoff · 13 December 2026.** The checkout declares 0.3.0 and supports plan format 3. Distinguish it from older installed distributions. M1 through M3.1 are implemented. M3.2 is underway. The next visible product milestone is a local browser studio, followed later by cross-platform desktop.

## 1. Start here

1. Read the [reference drive study](milestones/M3.2.md) and the [software sequence](#4-software-development-sequence).
2. Follow [the contributor setup](#3-reproduce-the-baseline), run the offline demo and inspect a failed build. Keep generated projects and private provider state out of distributions.

### What works today

| Area | Working behavior | Boundary |
| --- | --- | --- |
| Phase 0 skill | A host agent can interpret a brief, sketches or CAD, author a plan and custom model, run checks and revise it | Host capabilities determine what inputs can be read. Custom Python executes locally with the user's permissions. |
| Phase 1 terminal | `mango` opens Textual. A quoted prompt starts a design. Plain mode, project history, cancellation, resume, revision, preview and explicit approval are available. | The standalone CLI accepts text. Recent projects are scoped to the working directory. |
| Provider integration | Codex, Claude Code and Gemini CLI adapters use native sign-in and subprocesses. A live Codex timer design reached review. | Claude and Gemini were tested with simulated responses and installed command options. Live generation is still unverified for those two. PATH discovery does not prove authentication. |
| Engineering | Validated JSON becomes local build123d geometry. The verifier reimports STEP, checks solids, interference and designated measurements, and produces a report. | Motion replay checks the ideal trajectory during builds. Component estimates, electrical interfaces and loaded behavior still require independent evidence. |
| Release | A reviewed ID and matching file hashes allow a versioned ZIP. | A design approval leaves physical checks open. No automatic purchasing, fabrication, firmware upload or hardware operation exists. |

### Product decisions to preserve

- Keep a one-prompt path. Proceed with clearly labeled defaults when reversible. Ask for a measurement or hardware choice when the missing fact determines whether a design can work.
- Keep the local demo, build, review and approval usable without a provider account. Let each provider own its credentials. Show the destination before switching providers and avoid silently retrying on another account.
- Treat imported files, model responses and logs as data. Keep generated design inputs declarative. Never execute provider-supplied code as part of the default build.
- Let requirements determine the checks. A repair must preserve acceptance criteria. A user-requested change may revise them with a visible explanation and a fresh review.
- Distinguish measured, simulated, estimated and physically observed evidence. Unavailable evidence stays open. Preserve the original inputs, failed runs and the specific version the user reviewed.

## 2. Architecture and change map

The terminal and skill share one build pipeline. Keep engineering decisions in the workflow and verifier so the TUI, plain CLI and skill report the same result.

| If changing… | Start in | Check alongside |
| --- | --- | --- |
| Commands, flags, project lookup | [cli.py](../src/mango/cli.py) | [CLI tests](../tests/test_cli.py), redirected stdin and exit codes |
| Screens, progress, keyboard shortcuts | [ui.py](../src/mango/ui.py), [studio.tcss](../src/mango/studio.tcss) | [Terminal tests](../tests/test_studio.py), real terminal |
| Provider launch, login, timeout, cancellation | [providers.py](../src/mango/providers.py) | [Adapter tests](../tests/test_providers.py) |
| Prompt contract, file writes, repair and resume | [workflow.py](../src/mango/workflow.py), [provider contract](../src/mango/contract.md) | [Workflow](../tests/test_workflow.py) and [integrity](../tests/test_integrity.py) tests, [project contract](../.agents/skills/mango/references/project.md) |
| Format versions, locking, legacy projects | [plan.py](../.agents/skills/mango/scripts/plan.py), [lock.py](../.agents/skills/mango/scripts/lock.py), [workflow.py](../src/mango/workflow.py) | [Integrity tests](../tests/test_integrity.py) and the [0.1.0 fixture](../tests/fixtures/make_legacy.py) |
| Shape vocabulary and parameter references | [geometry.py](../src/mango/geometry.py), [provider instructions](../src/mango/geometry.md) | [Geometry tests](../tests/test_geometry.py) and an exported STEP |
| Subprocess progress and project status | [runner.py](../src/mango/runner.py) | [Runner tests](../tests/test_runner.py), agreement with the skill helper |
| Component records and their checks | [components.py](../.agents/skills/mango/scripts/components.py), [project contract](../.agents/skills/mango/references/project.md) | [Component tests](../tests/test_components.py), Doodle's [components.json](../examples/doodle/components.json) |
| Planning, CAD, measurement, preview, archiving | [Skill entry point](../.agents/skills/mango/SKILL.md), [helper scripts](../.agents/skills/mango/scripts/) | [Kernel and approval tests](../tests/test_mango.py) |
| Packaging and resources | [pyproject.toml](../pyproject.toml), [package paths](../src/mango/__init__.py) | [Smoke test](../tools/smoke.py) and its [inspection tests](../tests/test_smoke.py) |

### Follow one request

1. `workflow.begin` reserves a project and saves the request, intent, provider, three attempts and empty acceptance criteria in `.mango.json` (format 1). The phase is `design`, `publish`, `build`, `demo` or `done`. Every writer holds `.mango/lock`. A completed session may still await approval.
2. The adapter sends the brief, the [provider contract](../src/mango/contract.md), the geometry instructions, the current design, any component records without reviewers' names, and any repair evidence, with local paths redacted, through stdin. The reply has exactly `plan`, `geometry` and `guide`. Each reply uses one of three attempts for the request, across restarts. The first valid plan freezes the acceptance criteria.
3. Mango first saves the validated reply in the session (phase `publish`), then writes `intent.txt`, `plan.json` (format 3), `guide.md`, `extras/geometry.json` (format 1) and the bundled compiler as `model.py`. A resume finishes an interrupted save, but refuses to overwrite a file edited in between. The session records the compiler digest. A model is replaceable if its digest matches that record, the bundled compiler or a released one. Any other `model.py` is custom, and revising it creates a separate project.
4. The helper snapshots inputs, including any `components.json`, into `runs/NNN/source/`, executes synthesis separately and verifies `assembly.step`. It replays any motion commands and checks any component records. A successful run includes `report.json`, `review.md`, `BOM.csv`, `preview.html`, `manifest.json`, the replay's files and STLs for designated print parts. A failed run may contain only a report and partial evidence.
5. The candidate ID combines the run number and the first 12 hexadecimal characters of the SHA-256 digest of the manifest. Approval rechecks the latest run, original sources and archived bytes, then creates `releases/vNNN.zip` with `approval.json`. Never modify an approved run to add new evidence.

**Change hazards.** The provider contract and the skill's project contract share one example plan, and a test keeps them identical. The browser for project history and the helper independently compute candidate validity. The wheel remaps skill and demo directories, and the smoke test lists every runtime resource. Changing a released compiler requires adding its digest to `LEGACY_COMPILERS`. Changing a format requires a version increase, a legacy reader and a fixture made by the released code.

## 3. Reproduce the baseline

Hosted CI is paused for the Actions budget. Run tests locally and record the commands and results in the handoff. Use a disposable checkout and [uv](https://docs.astral.sh/uv/). Python 3.12 is the reference interpreter. The package declares 3.11–3.13. Initial dependency installation can require network access. The automated suite uses local provider doubles and real geometry exports.

```sh
git status --short --branch
uv --version
uv sync --frozen --python 3.12
uv run --frozen mango --version
uv run --frozen python -m unittest discover -s tests -v
uv run --frozen python examples/doodle/extras/square.py
```

For a focused run replace the discovery arguments with `discover -s tests -p test_workflow.py -v`. `uv run --frozen python tools/parallel_tests.py` runs the same suite with one worker per CPU. `uv run --no-project --python 3.12 tools/smoke.py` automates the next two sections and writes `smoke-report.json` with every assertion. Run the full suite before merging. When diagnosing a failure, record the OS, architecture, Python, uv, package and provider CLI versions, exact command, fixture and first failing check. Redact account details and private project contents.

### Test the distribution in isolation

Run this POSIX shell sequence from the repository root. It creates a temporary directory and keeps the outputs for inspection. Use a fresh directory each time.

```sh
set -eu
scratch=$(mktemp -d)
echo "$scratch"
uv build --out-dir "$scratch/dist"
uv venv --python 3.12 "$scratch/venv"
uv pip install --python "$scratch/venv/bin/python" "$scratch"/dist/*.whl
cd "$scratch"
m="$scratch/venv/bin/mango"
"$m" --version
"$m" --plain demo > build.log
tail -5 build.log
"$m" --plain status doodle
"$m" --plain review doodle
"$scratch/venv/bin/python" robots/doodle/extras/square.py
```

| Baseline observation | Expected result on the original Doodle fixture |
| --- | --- |
| Test discovery | Run the current suite and record the exact revision and count. Report skips separately on other platforms. |
| Assembly | Nine valid solids, 100 × 84 × 92 mm, no detected overlap above 0.000001 mm³ |
| Fit and print | Both wheel gaps 3 mm, marker gap 0.25 mm. Only `print/deck.stl` is generated, oriented at Z = 0, 78 × 84 × 17.5 mm. |
| Review | Nineteen automatic passes and nine manual checks including six open component records, a candidate ID and no release ZIP |
| Ideal square | Four 50 mm strokes, worst corner error 0.12 mm and closure 0.00 mm to two decimal places. No bench result is implied. |

Check measurements within defined tolerances. STEP metadata can vary between builds, so compare geometry and report semantics across builds. For a single reviewed run, hashes must match exactly.

### Exercise failure and recovery

In the same scratch directory, keep the first candidate ID. Save a copy of `robots/doodle/plan.json` outside the project and change only `parameters.track` from 92 to 82. Run `"$m" --plain build doodle`. Expect a nonzero exit, interference and both wheel clearance failures. If using `set -e`, run the expected failure inside an `if` statement.

Restore the saved plan and rebuild. Confirm that the failed run remains readable, the new run has a different ID and the old ID cannot approve it. On this disposable fixture only, inspect the new preview and report, then exercise `"$m" approve doodle REVIEWED_ID` with the actual new ID. Verify each archived file against the manifest and compare the receipt ID. A second approval must leave the first archive unchanged. Automated equivalents live in `test_mango.py` and `test_runner.py`.

## 4. Software development sequence

**Definition of success.** From one brief a hobbyist can inspect a coherent virtual robot, replay its behavior, inspect the electronics, run its control code, understand the cost and see why a requirement failed. A revision must update every affected artifact and preserve the original evidence. The pilot ends with a reproducible digital project. Manufacturing, hardware procurement, bench trials and device control are deferred to a separate future decision.

### Completed foundations

| Milestone | Evidence | Maintain |
| --- | --- | --- |
| [M1.1](milestones/M1.1.md) and [M1.2](milestones/M1.2.md) | Install smoke, versioned inputs, locking, recoverable requests | Old projects readable, no duplicate model call after a saved reply |
| [M2.1](milestones/M2.1.md) and [M2.2](milestones/M2.2.md) | Motion schema, STEP agreement, trace, target and obstacle checks | Target independent of command generation, failed replay blocks review |
| [M3.1](milestones/M3.1.md) | Component records merged in #9 | Human provenance, explicit unknowns and private reviewer data |
| [M3.2 study](milestones/M3.2.md) | Reference motor and driver comparison, quantity export | Partial. Three vendor STEP models, pack envelope, proposed nets and power scenarios available. Actual loads, converter limits and mounting remain open |

### M3.2 · Complete the digital component pipeline

**Owner:** engineering core. **First fixture implemented.** Original Doodle still fails the reference drive comparison. [Doodle Drive](milestones/M3.2.md) passes it using separate motor, driver and controller records and 358.32 counts per turn. The geometry checks cover static interference and marker clearance. Hub engagement, mounting points, cable paths and swept clearances still need independent checks.

1. Split the catalog from project selection. Store manufacturer, exact orderable number, variant, revision, source date, units, tolerances, model fingerprint and redistribution terms. Record supplier region, price, currency and quotation date independently. Missing prices stay unpriced. Prefer documented parts with accessible drawings and alternatives. Verify actual availability before claiming it.
2. **Reference profile implemented.** Doodle Drive v1 checks instance pins, motor channels, return continuity and nominal domains. One netlist generates CSV and SVG. Local tests cover duplicate GPIO, supply overvoltage, incompatible logic and missing sources. Doodle Power adds a boost stage, an output interval and a direct controller branch. Next generalize signal thresholds, bus sharing and rail topology beyond the two profiles. Keep the existing conflict tests as regression cases.
3. [Doodle Power](milestones/M3.2.md#doodle-power) includes converter losses and pack current for no-load, partial-load and stall scenarios. The [motion energy study](milestones/M3.2.md#motion-energy) adds independent ramped phases, per-wheel torque and speed, current, energy and repeated-cycle runtime estimates. Next derive mass distribution, center of mass and yaw inertia bounds from the assembly. Separate measured inputs from scenario ranges. Record formula, unit, inputs and source for each result. No unsupported assumption may yield a pass.
4. **[BOM comparison implemented](milestones/M3.2.md#costs-and-substitutions).** Component-backed runs reconcile instances, off-model supplies and tools. The CLI compares known subtotals and shows unpriced lines and suggested rechecks. Next extend the read-only comparison to proposed edits within one project and compute an invalidation list from actual dependencies. A motor edit invalidates mounting, netlist, loads, encoder conversion, firmware, simulation, renders and BOM.
5. Move comparison logic into pure functions returning typed results. Keep CLI parsing, provider I/O, STEP loading and report rendering at boundaries. Add a versioned analysis artifact to the candidate manifest. Hold user constraints fixed across repairs.

**Exit test.** Rebuild both fixtures from a clean wheel without network access. Verify the original mismatch, then independently reproduce one current calculation, one dimensional check and one trajectory on the variant. Break a pin assignment and require a diagnostic that links the exact component, net and requirement. Replacing a part must leave the earlier candidate intact.

### M3.3 · Browser workspace, next user-facing milestone

**Owner:** product and application engineering. Begin the read-only viewer alongside M3.2. The first interactive release depends on stable project, job and evidence interfaces. Use a thin local Python service and a typed browser client. Keep the terminal and browser on the same build and review functions.

- **W1 — Open a project.** Define read-only project, run, manifest and artifact endpoints. Load a saved run with no provider call. Present one large 3D viewport, a compact prompt and revision history panel, and a contextual inspector. Use warm neutral surfaces, mango accents, crisp type and consistent selection states. Render actual exported meshes. Keep STEP for measurements and export. Provide orbit, fit, section, explode, hide, isolate, keyboard focus and a reset camera.
- **W2 — Design from a prompt.** Stream ordered job events for requirements, CAD, electronics, verification and repair. Support cancellation, reconnection from the last event, retry and resume. Show the last valid assembly while a revision builds and clearly mark it as previous. No optimistic pass badges. Use a mobile inspector sheet and a reduced-motion mode.
- **W3 — Investigate failures.** Link mesh, feature, BOM line, pin, check and trace by stable ID. Scrub simulation time and highlight the first failure at its pose. Compare revisions using geometry overlays, dimension deltas, signal changes, price and code diffs. Let the user request a targeted revision with the selected part as context.
- **W4 — Review.** Show assumptions and open evidence before approval. Submit the exact displayed candidate ID, revalidate on the server and reject a stale tab. Export the same archive as the CLI. Never expose provider credentials, arbitrary filesystem paths or generic command execution to browser requests. Bind locally by default, authenticate the session and restrict origins and artifact access.

**Exit test.** With a scripted provider, create a project, disconnect during generation, reconnect, select a collision, request a fix, replay and export. Compare the candidate and measurements with CLI status. Cover simultaneous tabs, hostile filenames, inaccessible resources, missing WebGL and offline viewing. Inspect 1440, 1024, 768 and 390 px layouts. Ask five new users to find a failed requirement and repair it. Target four independent completions and zero unnoticed stale approvals.

### M4 · Firmware and software-in-the-loop

**Owner:** control software. Begin host behavior tests with M3.2. Bind a specific supported board model only when its real pin and peripheral definitions are recorded.

1. Compile a constrained behavior graph into a deterministic controller with a virtual clock, sensor inputs and actuator outputs. Include startup, idle, execution, cancellation, restart and fault handling. Generate editable source, pin mappings, dependency lock and build instructions from reviewed templates.
2. Run a host build and an isolated cross-compile using pinned tools. Store compiler identity, source digest, binary size and diagnostics. Never flash a device. Test replay with quantized encoders, jitter, lost events, timeouts and reversed polarity.
3. Feed controller outputs into the simulated plant and simulated sensors back into the controller. Compare against independent target traces. Retain the simple kinematic model as an oracle. Add slip, friction, actuator limits and load sensitivity with recorded seeds and a timestep convergence study.
4. Expose the source, compile results, plots and first divergence in the browser. Tie every plot to a run digest. Add an articulated flag mechanism as a second fixture to prevent rover-specific assumptions.

**Exit test.** A clean host reproduces a nominal trace and a fault trace per fixture. A 60 mm stroke must fail a 50 mm target. A mid-sweep obstacle must fail even with clear endpoints. The compiled controller enters its specified fault state on sensor loss. Neither provider nor device access is needed to replay the evidence.

### M5 · Digital release quality

**Owner:** verification and product. Add scaled image and CAD intake with provenance and explicit data-sharing choices. Produce reproducible orthographic views, dimension overlays, motion playback and an offline review bundle. Distinguish visual meshes from exact measurement geometry. Keep a benchmark set spanning Doodle, an articulated mechanism and a third unfamiliar brief.

Measure first-pass success, bounded repair success, elapsed time, calls, unsupported requirements, false passes, missing BOM evidence and controller divergence. Publish sample sizes and failures. Gate on zero known false passes in required fixtures, no silent loss of user constraints and repeatable offline replay. Require all applicable stages to pass or state exactly what remains unknown. A generic successful CAD build alone cannot claim complete digital validation.

### M6 · Cross-platform desktop application

**Owner:** desktop and provider integration. Reuse the browser client and local service. Evaluate a packaged webview against a bundled browser using rendering parity, startup, package size and update recovery. Keep provider adapters on the device. Discover installed subscription-backed CLIs, show availability separately from sign-in, launch their supported login flows and honor explicit model selection. Never extract session tokens, copy credential stores or silently switch accounts.

Test macOS, Windows and Linux for missing executables, changed PATH, expired sessions, cancellation, process cleanup, large project paths, offline use and signed update rollback. A desktop-created project must reopen in the terminal with identical evidence, and vice versa. Release per platform only after its install, upgrade, uninstall and project-preservation tests pass.

### Deferred decision

Revisit manufacturing only after the software release gates above, separate user direction and an explicit review of remaining physical risks. Do not schedule purchasing, printing, wiring, flashing or motion tests in these milestones.

## 5. Verification and release procedure

### Regression matrix

| When | Procedure | Evidence to keep |
| --- | --- | --- |
| Every change | Run the affected test module, then the complete offline suite. Add a test reproducing each repaired defect. | Test counts, durations, failures and skips |
| Contract or prompt change | Replay fixed valid, malformed, incomplete and contradictory responses. Include a response that attempts to change limits or supply code. | Parsed fields, rejection reasons, call counts and unchanged source hashes |
| CAD or verifier change | Rebuild Doodle. Test touching bodies, volume overlap, a missed cut, rotated print orientation, duplicate instance labels, invalid topology and a changed print bed. | STEP measurements, failed check IDs, print meshes and before/after reports |
| Terminal change | Use Textual pilot tests and a real terminal at 80 × 24 and 60 × 18. Test keyboard-only operation, resize, no color, cancellation, restore, failed provider login and approval cancellation. Repeat a build with redirected stdout. | Screen captures, exit codes, evidence of terminal restoration and no orphan process |
| Preview change | Open offline at desktop and phone widths. Orbit, pan, zoom, reset, hide parts and restore them. Try long names and literal HTML-like labels. | Screenshots, matching part counts and no unexpected network requests |
| Provider adapter change | Run fake executable tests first. Check timeouts, rate limits, missing executables, shell characters, file references, child cleanup and diagnostic redaction. | Sanitized outcome per adapter, including whether generation was simulated or live |
| State or release change | Test interrupted writes, concurrent changes, wrong IDs, modified sources and artifacts, repeated approval, missing files, symlinks and disk-full errors. | Original digest, rejection reason and absence of partial or overwritten releases |
| Release candidate | Build and install outside the checkout, run the demo and the currently supported project fixtures, then test an upgrade from the last published version. | Source revision, checksums, dependency lock, platform matrix and migration report |

### Live provider acceptance

Use a disposable project, a public test brief and an account authorized for usage. Keep these checks opt-in and outside normal CI. Run `mango providers`, record each installed CLI version, then run the following separately for each provider with a fresh output directory.

```sh
mango --plain --provider codex -o trial-codex "Design a desktop timer with a rotating hand, a 55 mm square printed base and a purchased timer module. Model the base, module and hand."
mango --plain review trial-codex
mango --plain revise trial-codex --provider codex "Make the base 60 mm square and retain the other requirements."
```

Substitute `claude` or `gemini` in both provider flags and the folder name for the other trials. Confirm that the first assembly contains the intended parts and actual dimensions. Check the revised dimensions against the new brief, preservation of the earlier run, and visibility of any unresolved hardware claims. Test a missing sign-in with a disposable profile or mock. Never sign someone out to create a failure.

For each trial record provider and model identifiers, versions, time to first review, request count, repair count, final status, independently checked dimensions and reason for any failure. Track first-pass success separately from eventual success. A plausible rendering alone cannot establish prompt fidelity. Repeat the same briefs after a provider upgrade and retain the raw counts alongside percentages.

### Troubleshooting

| Symptom | First investigation | Recovery |
| --- | --- | --- |
| Demo works in repo only | Inspect the wheel contents and package resource paths | Fix packaging and repeat the isolated installation |
| Provider listed but generation fails | Check the provider's own login, model selection, quota and supported flags | Resolve in the native CLI, then explicitly resume the same project |
| Repeated geometric failure | Inspect the first failed check, original limits, feature dependency and exported pose | Repair the smallest affected feature. Stop if constraints conflict and present the tradeoff. |
| Changed or stale candidate | Compare editable inputs with the last snapshot and check for a newer run | Preserve edits, rebuild and review a new ID. Never rewrite the manifest to force approval. |
| Interrupted or unfamiliar project | Inspect session phase, source provenance and latest report without executing project code | Back up the directory. Resume a recognized session or rebuild trusted files in a copy. |
| Simulation passes but hardware fails | Match physical part revisions, calibration and environment to the recorded assumptions | Suspend the affected claim, retain traces and add a regression case before retesting |

### Release and rollback

1. Name a release owner and independent reviewer. Record the exact source revision, milestone, supported targets and open issues. Review licensing for redistributed assets, component data and dependencies before distribution.
2. Require the offline suite, installed-wheel demo, documented upgrade behavior and evidence for every supported provider or device claim. Block release for lost work, leaked credentials, unintended external actions, false verification passes or approval of changed content.
3. Build from the reviewed source with `uv build`. Record SHA-256 digests of both the wheel and source archive. Keep the release record, test matrix, migration notes and prior known-good distribution. Publishing is a separate maintainer action.
4. If a release regresses, pause distribution, preserve the failing project and logs, and reproduce in a disposable copy. Install the previous verified wheel in a fresh environment. Read older projects from backups when the format changed. Never downgrade the only copy in place.
5. Re-run the clean-install demo and the failing fixture, document affected versions and issue a corrected build. Preserve all historical approval receipts. Revalidate any candidate affected by a verifier defect.

## 6. Handoff checklist

Before handing off a milestone, attach this record to the issue or delivery note. Leave unknown fields explicitly open.

```text
Milestone and owner
Reviewer and review date
Source revision or bundle digest
Supported platforms and environment versions
Changed contracts and migration procedure
Reproduction command and fixture location
Automated results, skips and known failures
Live provider runs and usage scope
Simulation assumptions and evidence paths
Physical tests, authorization and outstanding checks
Artifact identifiers and checksums
Known risks, decision owner and next experiment
Rollback distribution and backup location
First task for the next contributor
```

### First assignments

- Engineering core — preserve all three Doodle fixtures and the original missing supply case. Next reconcile known component masses and CAD instance positions. Report missing masses and conservative center-of-mass bounds before using inferred inertia in the energy model. Keep the editable mass assumption and static scenarios available. The read-only browser viewer can consume the versioned run files in parallel.
- Browser lead — define W1 project and artifact responses using the existing Doodle run. Show the assembly and linked checks without invoking a provider.
- Verification lead — prepare the missing-rating, incompatible-pin and stale-revision cases before enabling edits. Choose the first firmware target only after reviewing its interface data.
