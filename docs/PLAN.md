# Mango development plan and engineering handoff

**Baseline** — 0.1.0, reviewed 12 December 2026. Now 0.3.0: 0.2.0 versioned the project formats and compiler (M1.2), and 0.3.0 adds plan format 2 with motion data (M2.1). M2.2 moves plans to format 3 and should be released as 0.4.0.  
**Milestones** — M1.1 (reproducible baseline) and M1.2 (project integrity) passed their exit tests locally and in CI on Linux and macOS, and are merged ([pull request #1](https://github.com/keivalya/mango/pull/1)). M2.1 (motion contract) is merged and released in 0.3.0. M2.2 (run and review) is merged ([pull request #7](https://github.com/keivalya/mango/pull/7)) and passes in CI on Linux and macOS. M3.1 (component records) passes locally on a branch. See the [M1.1](milestones/M1.1.md), [M1.2](milestones/M1.2.md), [M2.1](milestones/M2.1.md) and [M2.2](milestones/M2.2.md) records.  
**First new capability** — M2.1 and M2.2: a motion specification checked against the exported assembly, and a replay of its commands that blocks a design that misses its path or hits an obstacle

Mango should let a hobbyist describe a robot, see what it will do, discover problems before buying parts and build a working prototype with understandable instructions. Use one robot to prove that sequence end to end before expanding the range of machines. Start with **Doodle**, the two-wheel marker robot already in the repository.

Phases 0 and 1 describe the implementation at handoff. Later milestones, targets and ownership roles are proposals. Advance by passing the stated tests. No release dates, hardware purchases or staffing commitments are assumed.

## 1. Start here

**Transfer risk.** At the time of writing, the only tracked file at local HEAD `5d2f1da` was the original README. The implementation, tests, skill and lockfile were in the working tree. A clone of that commit alone cannot reproduce this work. The maintainer should review the file inventory, preserve the implementation in a reviewed revision or source bundle, then repeat the clean-install procedure from that exact transfer. Record the resulting revision or bundle digest here.

1. Run `git status --short --untracked-files=all` and `git ls-files`. Preserve the hidden skill directory and relative link at `.claude/skills/mango`. Check that the link resolves after transfer.
2. Include `src/`, `.agents/skills/mango/`, `.claude/skills/mango`, `examples/doodle/` source, `tests/`, `docs/`, `README.md`, `pyproject.toml`, `uv.lock` and `.gitignore`. Exclude local environments, provider credentials, caches, generated runs, private briefs and user archives.
3. Personal projects under `robots/` are ignored in this checkout. Back up any desired project separately, with permission. The local `desk-timer` smoke test is optional evidence. No test should depend on it.
4. Follow [the contributor setup](#3-reproduce-the-baseline), run the offline demo and inspect a failed build. Start M1.1 before changing project formats.

### What works today

| Area | Working behavior | Boundary |
| --- | --- | --- |
| Phase 0 skill | A host agent can interpret a brief, sketches or CAD, author a plan and custom model, run checks and revise it | Host capabilities determine what inputs can be read. Custom Python executes locally with the user's permissions. |
| Phase 1 terminal | `mango` opens Textual. A quoted prompt starts a design. Plain mode, project history, cancellation, resume, revision, preview and explicit approval are available. | The standalone CLI accepts text. Recent projects are scoped to the working directory. |
| Provider integration | Codex, Claude Code and Gemini CLI adapters use native sign-in and subprocesses. A live Codex timer design reached review. | Claude and Gemini were tested with simulated responses and installed command options. Live generation is still unverified for those two. PATH discovery does not prove authentication. |
| Engineering | Validated JSON becomes local build123d geometry. The verifier reimports STEP, checks solids, interference and designated measurements, and produces a report. | Checks cover the modeled pose. Component envelopes and mass assumptions can be estimates. Doodle's ideal motion script is separate from the automatic checks. |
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

Use a disposable checkout and [uv](https://docs.astral.sh/uv/). Python 3.12 is the reference interpreter. The package declares 3.11–3.13. Initial dependency installation can require network access. The automated suite uses local provider doubles and real geometry exports.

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
| Test discovery | 36 passing tests at handoff, 45 after M1.1, on the reference Mac. Report skips separately on other platforms. |
| Assembly | Nine valid solids, 100 × 84 × 92 mm, no detected overlap above 0.000001 mm³ |
| Fit and print | Both wheel gaps 3 mm, marker gap 0.25 mm. Only `print/deck.stl` is generated, oriented at Z = 0, 78 × 84 × 17.5 mm. |
| Review | Fifteen automatic passes (six of them motion checks), three manual checks, a candidate ID and no release ZIP |
| Ideal square | Four 50 mm strokes, worst corner error 0.12 mm and closure 0.00 mm to two decimal places. No bench result is implied. |

Check measurements within defined tolerances. STEP metadata can vary between builds, so compare geometry and report semantics across builds. For a single reviewed run, hashes must match exactly.

### Exercise failure and recovery

In the same scratch directory, keep the first candidate ID. Save a copy of `robots/doodle/plan.json` outside the project and change only `parameters.track` from 92 to 82. Run `"$m" --plain build doodle`. Expect a nonzero exit, interference and both wheel clearance failures. If using `set -e`, run the expected failure inside an `if` statement.

Restore the saved plan and rebuild. Confirm that the failed run remains readable, the new run has a different ID and the old ID cannot approve it. On this disposable fixture only, inspect the new preview and report, then exercise `"$m" approve doodle REVIEWED_ID` with the actual new ID. Verify each archived file against the manifest and compare the receipt ID. A second approval must leave the first archive unchanged. Automated equivalents live in `test_mango.py` and `test_runner.py`.

## 4. Milestone sequence

The critical path is a reproducible package, a versioned project format, motion and electronics evidence, a compiled controller, then a measured build. M2 and M3 can proceed in parallel after M1.2. M4 requires both. M5 requires a named hardware configuration and a human test lead. M6 input work can start earlier if it keeps the Doodle path stable.

| Milestone | Accountable role | Deliverable that closes it |
| --- | --- | --- |
| M1.1 | Maintainer | A second machine builds and runs the transferred source without private state |
| M1.2 | Workflow owner | Versioned inputs and recoverable sessions, with backward-compatibility tests |
| M2.1–2.2 | Robotics engineer | A deterministic movement trace with a reproducible failure and repair |
| M3.1–3.2 | Electrical and mechanical leads | One sourced Doodle configuration with interface and budget checks |
| M4.1–4.2 | Embedded engineer | Reproducible firmware build and a host-side behavioral test report |
| M5.1–5.2 | Hardware test lead | A documented prototype, physical measurements and an independent rebuild |
| M6.1–6.2 | Product and release leads | Broader input support, usability evidence and a release candidate |

Assign each role to a named person in the milestone tracker. One contributor can cover multiple roles. Use a second reviewer for the engineering claims and release evidence. Record unresolved choices and the person who can decide them.

### Phase 1 follow-up · Make the current workflow dependable

**M1.1 — Reproducible baseline.** Add CI jobs for locked dependency installation, test discovery, wheel creation, an isolated offline demo and archive inspection. Start with macOS and Linux on 3.12. Check 3.11 and 3.13 separately. Exercise Windows process cancellation and path handling before advertising Windows support. Inspect the built wheel for the skill, geometry instructions, TUI stylesheet and Doodle inputs. Reject private projects, releases, caches or credentials in packages.

**Exit test.** A contributor with a clean checkout and no provider login follows section 3. Capture the jobs, versions, run report and any skipped tests. Break one packaged resource deliberately in a test fixture and verify that the smoke test detects it.

**Status.** `tools/smoke.py`, `tests/test_smoke.py` and `.github/workflows/ci.yml` implement this milestone. The exit test passed on macOS with Python 3.11, 3.12 and 3.13. CI passed on Linux and macOS. The first experimental Windows run found three defects. With them fixed, Windows passes the suite and the smoke test but stays experimental until cancellation is tested. Details and fixed defects are in [the M1.1 record](milestones/M1.1.md).

**M1.2 — Project integrity.** Give plans, geometry, reports and session state explicit format versions. Read today's unversioned fixtures as legacy data. Migrate a copy, retain the original and refuse unknown future versions with a recovery message. Extract the provider contract into a maintained resource so changing a documentation heading cannot break generation. Record compiler version and digest separately from hand-edited source.

Persist the original acceptance criteria, remaining repair count and current stage across restarts. Make the transition from validated response to saved project recoverable across all files. Serialize competing writers per project and recheck the input digest before publishing a result. Make pending revisions visible in list, status, review and approval. Keep previous candidates viewable and prevent a pending request from being mistaken for an approved revision.

**Exit test.** Interrupt before and after each file write, during verification and during archive creation. Resume twice. Prove no mixed-generation files, silent overwrites, extra repair allowance or second model call for a saved build. Race two writers. One must receive a clear conflict. Run legacy fixtures and compare their measurements.

**Status.** Merged, and passing on Python 3.11 to 3.13 locally and in CI. `tests/test_integrity.py` holds the exit tests, and a project made by the 0.1.0 code is the legacy fixture. Details, decisions and open items are in [the M1.2 record](milestones/M1.2.md).

### Phase 2 · Simulate behavior before fabrication

**M2.1 — Motion contract.** Define optional link and joint data keyed by stable part IDs. Specify coordinate frames, zero pose, axis, limits, units, actuator mapping, wheel diameter, track and contact points. Start with fixed and revolute joints. Add a time-stamped command sequence and independent target path. Keep mechanical dimensions in one place. Compare wheel locations and diameter against exported solids to catch inconsistent geometry.

**Status.** Merged and released in 0.3.0, passing in CI. Plan format 2 adds the optional `motion` section. Doodle declares its axles, encoders, drive, glide, pen and square, and six `motion_*` checks compare that data with the exported solids. Details and decisions are in [the M2.1 record](milestones/M2.1.md).

**M2.2 — Run and review.** Move the logic demonstrated in [square.py](../examples/doodle/extras/square.py) behind a deterministic differential-drive simulator. Record tool version, timestep, initial pose, input digest, assumptions and seed when randomized. Produce a trace, trajectory preview and requirement-linked metrics for corner error, final pose, clearance and limit violations. Show the first failing time, parts and measured margin in the TUI and plain output. Add the results to the manifest before issuing the review ID.

**Exit tests**

- Simulate straight travel, a stationary turn, reversed travel and the Doodle square. Compare against independent analytical targets. Doodle's ideal worst corner error must remain at most 1 mm. Preserve the baseline of approximately 0.12 mm for its original parameters.
- Change the command to 60 mm while keeping the target at 50 mm. Reverse one encoder sign and introduce an obstacle intersecting the swept path in separate fixtures. Each must fail a named check.
- Repeat with half the timestep. Document the convergence tolerance and any risk of missed collisions between samples. Mark unsupported dynamics, surface friction and motor loads as unknown. A motion requirement with no supported simulation must remain visible for review.
- Add a second fixture with a hinged flag and an obstacle clear at both endpoints but intersecting mid-sweep. Use it to decide whether a general physics engine is warranted. Retain the lightweight path for the offline demo.

**Status.** Merged through [pull request #7](https://github.com/keivalya/mango/pull/7), passing in CI on Linux and macOS. Every build replays the commands in an exact kinematic model and checks the path, corners, joint limits and obstacle clearance on the exact solids. It refines between samples, so the timestep cannot hide a failure. A failure blocks the candidate, and the repair loop receives its time and margin and can correct the design. Plan format 3 adds obstacles. The hinged flag is caught mid-swing at any timestep, and the record recommends no physics engine yet. Details and decisions are in [the M2.2 record](milestones/M2.2.md).

### Phase 3 · Choose real components and validate interfaces

**M3.1 — Component records.** Select one controller, motor pair, encoders, driver, power source, wheels and mounting method for Doodle. Keep the choices open until the electrical lead verifies part numbers and revisions. Each record should carry dimensions, mounting data, mass, operating limits, pin functions, evidence URL or measurement record, date, uncertainty and redistribution rights. Distinguish purchased, printed and consumable items. Capture wire, fasteners, adhesive, shims and tooling even when absent from CAD.

**Status.** Implemented on branch `m3.1-components` and passing locally. An optional `components.json`, kept by people, records each part's kind, part number, revision, values with units, tolerance and dated sources, pins, mounting and verification. It also lists what the CAD leaves out. Every build checks it against the plan and the solids: an oversized part, a wheel that differs from the drive or an encoder that differs from the commands fails, and estimates and unknown values stay open. Doodle's 14 records are proposals until the owner chooses a kit and budget. Details and decisions are in [the M3.1 record](milestones/M3.1.md).

**M3.2 — Engineering checks.** Generate a connection table, power budget, load and torque estimates, center-of-mass estimate and a quantity-based BOM from the same component IDs. Include operating cases, unit conversions and input provenance. Keep supplier prices dated and separate from geometry. Flag missing ratings, incompatible interfaces, occupied pins, insufficient clearance and unverified availability. Offer alternatives with the affected requirements and required redesign.

**Exit tests.** A reviewer independently reproduces one power calculation and one mechanical calculation from the recorded sources. Tests inject incompatible supply ranges, duplicate pins, reversed units, a missing rating, an oversized module and a replacement wheel. A contradiction fails. Missing evidence stays unknown. Changing a wheel invalidates geometry, movement and control results. No test orders components.

### Phase 4 · Generate and test control software

**M4.1 — One supported board.** Select a board and toolchain only after M3. Publish the board revision, pin map, toolchain version, dependency lock and build command. Generate firmware from reviewed templates and validated behavior data. Keep platform-independent control logic separate from the board adapter. Store source, build log, binary digest and toolchain metadata with the candidate. Compilation must be a distinct operation from device upload.

**M4.2 — Behavioral parity.** Replay the same commands and timestamped sensor traces through the simulator and a host build of the controller. Cover initialization, idle, action, completion, cancellation, stale inputs and faults. Report the first mismatch by time and expected versus observed state. Require explicit operator authorization for any later device interaction.

**Exit tests.** Build from a clean toolchain twice, compare outputs and explain any nondeterministic metadata. Inject an encoder stall, disconnected input, timeout, restart midway and an invalid pin map. Verify the controller reaches the documented idle or fault state. No default build, CI job or approval command may open a device, upload a binary or command motion.

### Phase 5 · Validate the physical prototype

**M5.1 — Bench readiness.** The hardware lead reviews the candidate, actual component revisions, fabrication drawings, assembly access, wiring, operating limits and applicable manufacturer guidance. Define acceptance limits and stop conditions before testing. Keep prototype authorization separate from design approval. If the required equipment, evidence or supervision is missing, record the blocker and continue with software tests.

**M5.2 — Measure and revise.** Record a build ID linked to the candidate digest, deviations from the BOM, printer settings, dimensions of the fit coupon and finished deck, assembly photos, calibration values and observed failures. Keep raw measurements separate from derived summaries. Feed measured corrections into a new revision, then rerun dependent checks.

**Proposed Doodle acceptance protocol**

1. Confirm the assembled footprint stays below 120 × 120 mm and the 10 mm marker can be retained without lifting a wheel. Record wheel spacing, shaft fit, wheel freedom and actual radial clearance.
2. After the hardware lead authorizes the test, verify the approved controller and record a supervised calibration run. Stop on unexpected movement, binding, loss of control or any predeclared limit violation.
3. On a documented surface, draw five 50 mm squares under the same conditions. Record all four side lengths, closure gap, marking continuity and interventions for each trial. Proposed pilot targets are every side within 2 mm and closure within 3 mm on at least four of five trials. Confirm or revise those targets **before** collecting data.
4. Retain failed trials. Compare results with the ideal prediction and isolate wheel slip, effective track, marker drag and control error through one change at a time. Repeat the complete protocol after any change.
5. A second builder uses only the archived instructions and records missing steps. Close this milestone when they can reproduce the build and accepted behavior without undocumented assistance.

### Phase 6 · Expand inputs and prepare a public beta

**M6.1 — Richer intent and revisions.** Add explicit attachment selection for sketches, reference images and CAD. Show what will leave the machine. Ask for a scale reference where needed. Keep original files immutable, validate units and imported geometry, and treat embedded instructions as untrusted data. Add a revision comparison for requirements, geometry, costs, check outcomes and unresolved risks. Defer broad CAD feature expansion until specific reference projects demonstrate a need.

**M6.2 — Usability and reliability.** Test the onboarding flow with at least five first-time hobbyists. Ask them to launch the demo, find a manual check, change a requirement, recover from an interrupted build and locate the correct artifact. Record time, mistakes and points requiring help. Proposed target is four of five completing the sequence independently and all five recognizing that approval does not operate hardware. Address repeated failures and repeat with new participants.

**Exit test.** Run the release procedure below on the declared platforms. Publish a compatibility table with actual provider versions tested, known limitations, privacy behavior and recovery instructions. Keep unsupported providers or devices labeled experimental until their acceptance evidence exists.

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

### Decisions still open

| Decision | Needed by | Evidence to collect |
| --- | --- | --- |
| Which systems can be advertised as supported? | M1.1 | Clean-install and cancellation results per platform |
| Which simulation backend is justified? | M2.2 | Collected in the [M2.2 record](milestones/M2.2.md): the kinematic replay is recommended until hardware traces or a dynamics requirement call for more |
| What is the first hardware kit and budget? | M3.1 | Actual availability, interface compatibility, measured dimensions, total cost and owner approval |
| Which board and toolchain should ship first? | M4.1 | M3 pin and power requirements, deterministic build and host test support |
| What physical tolerances and stop conditions are acceptable? | Before M5 trials | User intent, available measurement equipment and engineering review |
| What distribution and support model should the beta use? | M6.2 | Licensing review, packaging evidence, usability results and maintainer capacity |

**Next contributor's first change.** Release M2.2 as 0.4.0. Review M3.1, and choose Doodle's kit and budget so its records can name real parts. Then start M3.2.
