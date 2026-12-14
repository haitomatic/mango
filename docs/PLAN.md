# Mango development plan and engineering handoff

**Handoff · 13 December 2026 · base `300f77c` · M3.2 merged in #39 · M4A on `m4a-virtual-controller` (#40) · M4B on `m4b-firmware-generation` · M4C next**

Mango 0.3.0 uses plan format 3. M1 through M3.1 are implemented. M3.2 component work continues alongside the browser workspace. Managed Studio projects support prompt creation, conversational revisions and part comparison. Studio replays a saved run's motion, opens failed builds from a hash-checked record, shows a motion failure at the exact pose where it first occurred and corrects that failure for the part it names. **The six [W3.2](#w32-motion-playback-and-failure-inspection) steps are implemented. The unified first visit and direct part comparison are merged. W4 now supports approval and verified ZIP downloads in managed Studio sessions.** **M4A adds a deterministic virtual controller.** `mango control PROJECT` derives a controller contract from a reviewed candidate and replays nominal, reverse, cancel, fault and lost-feedback cases on an integer clock against an ideal plant. **M4B generates firmware.** `mango firmware PROJECT` writes readable C for the Raspberry Pi Pico, compiles it for this computer and checks that the compiled controller reproduces every virtual trace byte for byte. `--pico` cross-compiles a reproducible Pico binary. Running it on a board, a physical plant model and the desktop app remain future work.

## 1. Start here

1. Start with the [product experience](#product-experience) and its [implementation sequence](#implementation-sequence-and-ownership).
2. Read the [reference drive study](milestones/M3.2.md) and the [software sequence](#4-software-development-sequence).
3. Follow [the contributor setup](#3-reproduce-the-baseline), run the offline demo and inspect a failed build. Keep generated projects and private provider state out of distributions.

### Current priorities

Read [Mango and Makeable](PRODUCT.md) for the public product comparison, evidence behind our positioning, web and desktop direction, and the proposed usability study. The immediate test is whether someone can see a robot miss a target, repair it and explain the difference. Keep manufacturing, public galleries and a new marketing site out of this iteration.

| Priority | Implementation and acceptance |
| --- | --- |
| Next · [M4C closed loop](#m4b-through-m4d) | Add a plant that keeps moving under drive, then promote the reversed-encoder and lost-count cases and add a tracking-error fault, so a reversed encoder cannot drive at full power for a second. See the [M4C handoff](milestones/M4.md#handoff-to-m4c). |
| Implemented · [M4B firmware](#m4b-through-m4d) | `mango firmware PROJECT [--out DIR] [--pico]` generates C11 source and Pico board support, compiles a host replayer with warnings as errors and requires every scenario to match the virtual controller byte for byte. All eight real-CAD Doodle builds pass and cross-compile for the Pico without warnings: 40.5 KB of flash, identical bytes on rebuild. See [M4 notes](milestones/M4.md#m4b--firmware-generation-and-compilation). |
| Implemented · [M4A controller replay](#m4a-first-delivery) | `mango control PROJECT [--out DIR]` replays six cases from a reviewed candidate's plan, parts and wiring. All eight real-CAD Doodle builds pass. A driver swap changes only pin levels, a motor swap only counts. The plant is ideal. See [M4 notes](milestones/M4.md). |
| Verified locally · [Component changes](#m32d-studio-and-prompt-created-projects) | The inspection cart can swap and undo a declared driver. All [eight Doodle builds](milestones/M3.2.md#local-drive-matrix) reached review. Peak ideal path error was 0.192025 mm against 1 mm allowed. Live generation and first-time usability remain open. |
| P0 · Recovery | Local changes distinguish a queued stop from a saved checkpoint, isolate drafts by workspace and refresh the terminal provider list. Verify an immediate stop on create and resume, a normal pause after planning starts, blocked browser storage, a removed recent project and malformed session data. Never submit a replacement request automatically. |
| P0 · Playback | [Motion math](../src/mango/web/motion.js) is independent of the DOM. Its camera bounds handle large point counts without argument spreading. The failures list skips unrelated review context. Profile time and peak memory on long runs separately from CAD time. Recheck changed artifacts before displaying or accepting them. |
| Implemented · First visit | A blank design opens with a rotatable Doodle, prompt and **Try Doodle**. The example has a separate project, journal and write token. **Back to design** restores the draft from tab storage. Repeated clicks in one session reuse the example. Check restricted browser storage and cross-session recovery before promising durable drafts. |
| Implemented · Part comparison | Select a visible part, choose **Change this part**, type, **Update**, then **Compare**. The shortcut follows the displayed run. Keep **Conversation** for older results and the parts list for hidden geometry. Compare uses one camera and reports dimension changes. Next shorten the five-action path from a corrected check to its earlier evidence. |
| Implemented · W4 approval | Managed sessions confirm the displayed version under the project lock. Save the same verified ZIP as the terminal. Tests cover stale versions, pending changes, failed runs, duplicate approvals, edited inputs and a repacked ZIP with altered content. Next verify the handoff with first-time reviewers and measure memory use on larger assemblies. |
| Implemented · Motors and drivers | [Doodle Drive and Power](milestones/M3.2.md#change-motor-drivers-in-studio) support matched 5133/5135 motors and 2130/2135 drivers. Studio adapts board placement and wiring and compares the rebuilt models. |

For quick local regression checks run `node --test tests/motion.test.mjs` with Node 24+ and `uv run python -m unittest discover -s tests -p 'test_*studio*.py'`. Run `uv run python -m unittest discover -s tests -p test_jobs.py` for queue behavior. Follow with the [browser journey](milestones/M3.3.md) for interaction changes. Use a temporary output folder and scripted replies. Record action counts separately from machine-dependent wait times. These checks run locally without hosted Actions.

### What works today

[Quick start](../README.md) · [User guide](GUIDE.md) · [Studio walkthrough](milestones/M3.3.md)

**Current checkout · 0.3.0 · 13 December 2026.** Run `mango studio` to create and revise a robot. Opening a project path stays read-only. Try Doodle directly from the blank prompt without signing in.

| Area | Working behavior | Boundary |
| --- | --- | --- |
| Phase 0 skill | A host agent can interpret a brief, sketches or CAD, author a plan and custom model, run checks and revise it | Host capabilities determine what inputs can be read. Custom Python executes locally with the user's permissions. |
| Phase 1 terminal | `mango` opens Textual. A quoted prompt starts a design. Plain mode, project history, cancellation, resume, revision, preview and explicit approval are available. A result shows one finding and up to three actions. Approval sits in Review. | The standalone CLI accepts text. Recent projects are scoped to the working directory. |
| Studio W2.3 | Create a design, revise it from the same prompt box, view earlier requests and resume interrupted builds. | Managed projects only. Scripted provider tests exercise real CAD. |
| Studio W3.1 | Select a part, request a change and compare the same part across adjacent reviewable versions. | Targeting guides generation. It cannot guarantee that other parts stayed unchanged. Preview dimensions exclude internal geometry and placement changes. |
| Studio W3.2 playback | **Play motion** in Review moves the parts along the saved trace. It shows the requested and simulated paths and obstacles, and marks corners and timed failures. **Show the failure** opens the earliest failure at its exact pose, with its parts highlighted and its value against the limit. | Runs built before playback show paths without parts. Runs built before the exact pose was recorded show an interpolated pose, labelled. It replays the ideal kinematic model. |
| Studio W3.2 failed runs | A failed build writes `attempt.json`. Studio keeps the last reviewable run open, offers **See what failed** and opens the failed run's checks, parts and motion as recorded. | Never approvable or exportable. Runs that failed before this record existed stay unlisted. A build that stopped before geometry gets a diagnostic summary only. |
| Studio W3.2 correction | When a request fails, Studio opens its newest failed run, whose result leads with **Try correction**. It names the part and proposes a wording to edit, as it does from a failed check or the failure card in playback. **Correct** sends it as a repair that keeps the original limits. The new result states the check's value before and after. Conversation links it to the failed run, and **Compare** shows the part before and after. | Offered only for the newest failed run of the request still open, and only for a part that failure names. The service checks it all again. A failure that names no part takes a plain correction through **Edit**. |
| Saved project review | Inspect the model, checks, costs and history. Select, isolate, explode and section parts. Download STEP and compare versions. | A project path opens read-only. Returning to the tab refreshes History without replacing the selected version. Approval stays in the terminal. |
| Managed Studio W4 | **Review → Approve design → Confirm approval** saves a version once. **Save approved ZIP** verifies and returns its archived bytes. | Only the latest completed, unchanged version. Approval covers the digital design. Manual checks remain open. |
| Doodle studies | Doodle Drive adds proposed wiring. Doodle Power adds supply, motion energy, cost and balance studies. | Require local vendor CAD. The powered fixture has 27 passing checks and 16 manual items. Stability remains unresolved. Results depend on the selected fixture. |
| Provider integration | Codex, Claude Code and Gemini CLI adapters use native sign-in and subprocesses. A live Codex timer design reached review. | Claude and Gemini were tested with simulated responses and installed command options. Live generation is still unverified for those two. PATH discovery does not prove authentication. |
| Engineering | Validated JSON becomes local build123d geometry. The verifier reimports STEP, checks solids, interference and designated measurements, and produces a report. | Motion replay checks the ideal trajectory during builds. Component estimates, electrical interfaces and loaded behavior still require independent evidence. |
| Firmware (M4B) | `mango firmware PROJECT --out DIR` writes the controller in C11, its configuration from `controller.json`, a host replayer and Raspberry Pi Pico support, with a digest record. The host build must reproduce every virtual trace exactly. `--pico` cross-compiles with Pico SDK 2.3.1. `--verify` reports edited or missing files. | Raspberry Pi Pico only. No UF2, nothing flashed or run on a board. `--pico` needs the Arm GNU Toolchain and Pico SDK 2.3.1, which Mango never downloads itself. |
| Virtual controller (M4A) | `mango control PROJECT` derives `controller.json` from the latest candidate and replays startup, the plan, a reverse, cancel, an injected fault and a silent encoder on a 10 ms integer clock. Traces record state, targets, counts, drive, bridge output and pin levels. | Ideal plant, untuned policy, unverified polarity. One driver with IN/IN or PHASE/ENABLE control and catalog encoder motors. Output goes to a chosen folder and is not yet part of the run manifest. |
| Release | A reviewed ID and matching file hashes allow a versioned ZIP. | A design approval leaves physical checks open. No automatic purchasing, fabrication, firmware upload or hardware operation exists. |

### Browser handoff

| Start here | What opens | What survives |
| --- | --- | --- |
| `mango studio` | A blank browser project with one prompt. Sign in through the selected provider CLI first. | A private directory under `~/.mango/studio/designs/ID/` contains the project and a separate job journal. Save the printed reopen command. |
| `mango studio --design ID` | The same managed design, conversation and latest job. | A fresh session URL and write token replace the old ones. Only an explicit resume starts interrupted work again. |
| `mango studio --doodle` | The interactive, provider-free Doodle example. | Use the printed ID with the same flag to reopen. The legacy `--doodle-jobs` prints a link only. Its bundled preview is separate from the generated candidate. |
| `mango studio PROJECT` | Saved project review. | No browser write routes. Use `mango open PROJECT` for the standalone viewer. |

**Evidence at this handoff**

- **W2.0–W2.2** · `c987387` through `3bb322a`. Local job admission, checkpoint recovery, event replay and authenticated loopback transport are implemented. A request ID is bound to its payload. A live writer blocks conflicting work. POSIX helper lock inheritance was tested. Equivalent Windows orphan handling remains unverified.
- **W2.3** · `988731c` through `dc52641`. The Doodle trial and custom design workspace have been exercised in Chrome. Scripted replies drove real CAD builds, interruption, correction, a revision and a reload during the revision. An earlier live terminal trial does not establish live browser acceptance. Run the [provider matrix](#live-provider-acceptance) before claiming that coverage.
- **W3.1** · `047117c`. Four Studio job tests and four job service tests passed locally. JavaScript type checking passed. Browser checks covered selecting a base plate, revising its width from 75 to 70 mm, toggling the comparison at phone width, returning focus with Escape and restoring an unsent part-specific draft. See the [comparison screenshot](part-comparison.png). These were focused checks. A full release regression and participant study remain open.
- **W3.2 playback** · Branch `w3.2-motion`. Seven motion route tests cover:
  - a Doodle replay;
  - a nonzero start heading with an off-centre tool;
  - a joint-only mechanism and a tool on two joints;
  - a placement mismatch;
  - twelve refusals;
  - changed, oversized and absent evidence.

  A preview test checks the recorded origin against Doodle's axles and pen tip. JavaScript type checking passed. In headless Chrome, a keyboard playback task matched `trace.csv` at all five corners: readout, dot, drawn pen tip, body heading and both wheel angles. It left the project unchanged and restored the camera, and a deliberately reversed heading failed at the third corner. The renderer produced identical pixels and picks without the new options. Playback held 60 frames per second, at 9 ms per frame at 1440 px. See the [playback screenshot](motion-playback.png).
- **W3.2 failed runs** · Branch `w3.2-attempts`. Four attempt tests cover:
  - a failed run listed apart from candidates, never approvable, with no manifest served;
  - a build that stopped before geometry, which opens as a diagnostic summary;
  - a failed replay that plays with its failure marked between samples;
  - unsupported or changed records, which are refused.

  Two helper tests check the record written for an interference failure and for a model that raised. In headless Chrome, a keyboard task opened a failed Doodle run with **See what failed**, found no approval or export, paged to the motion path failure at 2.154219 s and returned with **Back to run 001**, focus restored and the project unchanged.
- **W3.2 first failing pose** · Branch `w3.2-first-failure`. Three simulator tests cover the recorded failure for a path error between samples and a missed corner, a contact and a clearance, and a joint limit. Each records the parts, the value against its limit and the exact pose, never the worst value. Three motion route tests cover the first failure served with its pose, obstacles, and refusal of malformed failure records; an older record still marks its time. A decision test covers the first time and parts carried into findings. In headless Chrome, **Show the failure** opened three failing Doodle builds at their first failure: a path error at 2.154219 s, between two samples, a contact with an obstacle at 0.561094 s and an older record at the same 2.154 s, labelled as interpolated. The dot and drawn tool matched the recorded pose, the named part was highlighted, Escape returned focus and the project stayed unchanged.
- **W3.2 correction** · Branch `w3.2-correction`. Two design job tests cover:
  - a correction of run 003's base width for the base plate: the repair diagnostic names the run, check and 90 mm, a reply that relaxes the 80 mm limit is refused, the next one passes as run 004 and the conversation records the part and the failed run, which keeps its attempt ID;
  - ten refusals that start no provider call: an older failed run, a changed record, a check that did not fail, a part the failure does not name, another request, a missing check or part, an edited report, and a failed run used as or named by a revision.

  A Studio job test sends the same correction over HTTP after a restart, refuses malformed and stale targets, and reads both runs after reopening. In headless Chrome, with scripted replies and real CAD, a failed request opened run 003. **Try correction** filled the target and a proposal, **Correct** built run 004, and Conversation offered **Open run 003** and **Compare** against "Before · 003 (failed)", also after a reload. For a cart that missed its line, **Try correction** on the playback card at 0.850 s sent "It first failed at 0.849531 s, measuring 1.005284 mm against a limit of 1 mm" with the request. Both paths passed at 1440 and 390 px.
- **W3.2 journey** · Branch `w3.2-ux-fixes`. `tools/studio_journey.py` walks the W3 exit test in headless Chrome with real clicks and taps, scripted replies and real CAD: create a drawing cart, reload while it plans, stop and resume, correct its failure, replay, change one part, compare, open the failed run from History, reload and check `mango status`. Its first run found three obstacles: **Try correction** sat three actions deep, nothing confirmed a correction had worked, and an open Conversation list covered the result actions. With those fixed, all 15 checks pass at 1440 and 390 px. From the failure, a correction takes two actions and its result reads "Motion path passes. 10.039 mm in run 003, now 0 mm." Each request ran once, every run kept the 50 mm line and its 1 mm limit, and `mango status` reported the version Studio showed. The offline Doodle start took one action.
- **Still open** · Paused work says only "Paused", without what is saved or whether resuming calls the provider again. Building shows its stage without elapsed time or recent output. Untimed failures, such as interference, open their evidence without a pose. Current comparison centers two meshes independently and shares the camera. It cannot establish that a part remained correctly positioned or that the complete assembly still fits.

### Product decisions to preserve

- Keep a one-prompt path. Proceed with clearly labeled defaults when reversible. Ask for a measurement or hardware choice when the missing fact determines whether a design can work.
- Keep the local demo, build, review and approval usable without a provider account. Let each provider own its credentials. Show the destination before switching providers and avoid silently retrying on another account.
- Treat imported files, model responses and logs as data. Keep generated design inputs declarative. Never execute provider-supplied code as part of the default build.
- Let requirements determine the checks. A repair must preserve acceptance criteria. A user-requested change may revise them with a visible explanation and a fresh review.
- Distinguish measured, simulated, estimated and physically observed evidence. Unavailable evidence stays open. Preserve the original inputs, failed runs and the specific version the user reviewed.

## Product experience

**Next product priority · validate browser editing with first-time users.** Someone opening Mango should be able to describe a product, see what it would do, resolve the most important uncertainty and leave with a reproducible digital design. A returning engineer should be able to reopen the exact revision and reach the evidence behind any claim. Use the same experience for both. Doodle is the working example inside Mango.

This section specifies the product direction. UX0 through UX2 are implemented. The terminal and managed Studio sessions create and revise designs. The portable viewer opens offline. Studio replays saved motion. Managed Studio and the terminal share one approval path. The [Studio handoff](milestones/M3.3.md) describes the current interface.

### How much to show

Give each state **one question, one primary action and up to two supporting actions**. A fourth visible control is reserved for an essential escape such as Stop, Cancel or Return to latest. Fewer is fine. Count visible feature entry points, including the toolbar and persistent navigation. A row repeated for each part is one selection task. Do not use that exception to put a toolbar on every row.

1. **First glance.** Show the product, the answer to the current question and the next useful action. For an assembly, show at most three facts chosen from its requirements. Keep any blocking issue visible even when that displaces a metric. Do not prompt for approval on first sight.
2. **One deliberate action.** Open the selected part, the most important issue or a focused task list. Replace the previous panel. Closing it restores the selection, camera, scroll position and keyboard focus.
3. **Evidence on demand.** From a claim, reach its source within two actions. Show the requirement, observed and target values, units, evidence type, assumptions, revision and supporting file. Keep full logs, raw IDs, hashes and complete tables available here and through the CLI.

Before adding a control, name the decision it enables, when it becomes relevant and which existing control it replaces. A menu of every engineering discipline still asks the user to understand the implementation. Use task names such as “Check fit”, “See motion” and “Review cost”. Keep selections, warnings and the current revision visible as context. For example, show the run name as text and offer history inside Review.

### The shortest useful path

The table describes the target interaction. The first action in each row gets visual priority. The prompt and its submit button form one action. These are states of one workspace. Users do not have to visit every row or pass through a setup wizard.

| Moment | What the user needs to know | Actions in view, in order |
| --- | --- | --- |
| First visit | What can I make? One focused input with a concrete example and a short note explaining where the brief goes. | Create design · Try Doodle · Open project |
| Return | Which version was I working on? Show the last local project and its actual state. Skip this screen for a direct project link. | Continue project · New design · Other projects |
| One necessary question | Which choice changes feasibility? State the consequence and offer a recommended answer when supported. | Use suggestion · Enter another value · Edit brief |
| Building | What is happening now? Show one actual stage, elapsed time and the most recent meaningful output. Mark any retained model “Previous revision”. | Stop · Show progress details |
| Interrupted | What is saved and what would repeat? Explain whether retry uses provider capacity. | Resume · View last result · Discard request |
| First result | Does this meet my brief? Show the assembly, most relevant measured result and highest-priority open issue. | Review result · Request change · Inspect |
| Failed requirement | What failed and where? Show the affected geometry, actual value, limit and one proposed correction. | Try correction · Change constraint · See evidence |
| Selected part | What is this and what depends on it? Show its identity, fit or role and one relevant uncertainty. | Isolate · Request change · Part evidence · Back |
| Revision | What will change? Show the request, affected outputs and requirements that stay fixed. | Apply change · Edit request · Cancel |
| Compare | Is the revision better? Show the largest consequential differences, regressions first, with the same camera. | Review new version · Keep previous · All differences |
| Review | Which claims are supported? Summarize limits, unresolved evidence and what approval covers. | Approve digital design · Request change · View evidence · Cancel |
| Handoff | Which files and revision am I taking away? Show the approved ID, contents and any sharing restrictions. | Save bundle · Inspect files · Continue designing |

**State overrides.** A failed requirement takes priority over review. If no supported correction exists, lead with “Describe a change”. A missing provider offers native sign-in and the offline example while retaining the prompt. An expired session preserves the draft. A stale tab offers “Return to latest” and “Compare” with approval unavailable. A missing artifact names the affected study and offers a rebuild where supported. Never substitute an older result without its revision label. Confirm discard only when it loses work. Keep completed runs immutable when choosing a previous version.

**One prompt by default.** Infer reversible choices, record them and make them editable from the result. Ask only when an answer materially changes feasibility, privacy, cost authorization or an explicit requirement. For “Draw a 50 mm square on paper”, proceed with a proposed drive layout. For “Fit my existing motor”, request its model or dimensions if missing. A provider change, attachment upload or change to an acceptance threshold must be visible before it happens. An automatic repair can change geometry while preserving the target. It cannot relax the target to clear a failure.

### Simplify the current surfaces

| Surface | Keep in the foreground | Move into context |
| --- | --- | --- |
| Browser workspace | Start with one heading and prompt. After creation keep the 3D model, **Review**, **Explore parts**, **Files** and the same prompt. While updating, show progress and **Stop** with the previous design labelled. | Open conversation on demand. Keep **Change this part** and **Compare** in context. Put measurements and check evidence under **Technical details**. Keep consequential warnings visible. |
| 3D inspection | Direct orbit and selection. When inspection is active show **Fit**, **View tools**, **Parts** and **Back**. | Replace the seven-button strip. Put view presets, explode and section in View tools. Selecting a tool replaces that menu with its parameter and Done. Keep zoom, pan, reset and a keyboard-accessible camera alternative. Show the cut position only while slicing. |
| Terminal home and work | Keep the focused prompt, offline demo and recent project. During work show the current operation and Stop. | Provider choice belongs next to the first provider-backed request or in settings. Retain Ctrl+P. Fold the scrolling log behind Details and announce only stage changes. |
| Terminal results | A short outcome, one actionable finding and **Review**, **Revise**, **Open 3D**. Incomplete work gets the recovery actions instead. | Put guide, files, full checks and history inside Review. Offer approval only from the review summary. Preserve existing commands, shortcuts, redirected output, JSON fields and exit codes. |
| Portable viewer and reports | Open on the model or a short decision summary. Let the recipient identify the run and outstanding issues immediately. | Keep camera tools and parts available on demand. Put detailed evidence beneath linked headings. Preserve standalone offline operation and the full artifact set. |
| Skill, future desktop and firmware | Use the same outcome, next decision and evidence labels. A firmware result answers whether simulated behavior matched the target. | Keep provider setup, compiler logs, pin maps and controller traces in the relevant details. Reuse the browser interaction model on desktop. |

Keep individual downloads in **Files** and leave the prompt out of read-only sessions. Keep individual draft files separate from **Save approved ZIP**. A download never implies acceptance. Engineering domains such as electronics, firmware and simulation enter through a requirement or a selected part. Adding a discipline should not add a permanent top-level tab.

### Doodle as the usability benchmark

Use **one “Try Doodle” entry**. Start with the existing offline demo and a visible 50 mm square goal. No sign-in, vendor downloads or choice among fixtures. Preserve the example and create an independent project for edits. Offer a saved preview while the first build runs only if it is clearly labeled “Example” and can be distributed. Otherwise show the goal and build stage. The drive and power variants remain optional engineering fixtures. When playback arrives, let a user watch the pen trace the square once and then ask for a different shape in the same workspace. Never show their results on the basic demo.

For the recorded Doodle Power run, the following is an example of the proposed summary. Generate every value from the selected candidate. Do not hard-code Doodle copy or thresholds in shared UI.

> **Doodle Power · Run 002**
>
> The simulated pen stayed within 0.192 mm of the 50 mm square. The allowed deviation was 1 mm.
>
> **Balance needs review.** Six part masses are estimated.
>
> **Review balance** · Inspect assembly · Export draft

Opening **Review balance** shows the support triangle and explains that the estimated centre lies 3.45 mm inside the supports, but the uncertainty bounds extend 18.32 mm outside. Lead with “Review mass inputs”. Offer the source records and calculation next. The overview does not need an inertia tensor, a list of sixteen manual checks or a runtime chart.

Apply this pattern to fit, cost, behavior and revisions.

- **Fit.** Show measured width 113 mm against the under-120 mm requirement. Selecting the dimension reveals the measured assembly, axes, tolerance and STEP file. A width failure should highlight the geometry responsible.
- **Cost.** Show “$94.38 priced so far · 11 unpriced items”. A comparison with Doodle Drive must explain that the earlier battery had no price. Never call the $18.94 difference a verified increase in total cost.
- **Behavior.** Open on the requested path and observed deviation. In W3, play or scrub to the first divergence. Show energy estimates separately. Repeated-cycle hours must travel with the assumed auxiliary current and a sensitivity explanation.
- **Change.** Try “Make it narrower and keep the same square”. Preserve the 50 mm target and original tolerance. Show width, clearance and path changes first. Flag new conflicts before offering approval. If a cheaper motor is proposed, identify affected mounts, encoder scale, wiring, control and cost evidence before substitution.

Repeat the tasks on an articulated mechanism before accepting the interaction model. Its first result should explain reach, motion limits or clearance as applicable. It should never inherit a wheel, battery or drawing-specific panel.

### Visual language and access

- Keep the current warm paper ground, charcoal type and mango accent. Reserve the strongest filled treatment for one next action. Use a restrained text label and icon for status. Separate the selected-part highlight from warning colors. Do not rely on hue alone.
- Use one main canvas and one temporary side panel. At desktop widths target at least two thirds of the working area for the model in the default state. Align controls on an 8 px spacing scale, use a small consistent type hierarchy and align numeric columns with tabular figures. Avoid decorative cards around every measurement.
- On narrow screens keep the product visible above a single bottom sheet. Show the result and next action in its collapsed state. Expanding a part or issue replaces the previous sheet. Provide explicit close and back controls, 44 px touch targets, readable labels and no essential hover-only actions. Avoid covering the model with the software keyboard.
- Preserve orbit, zoom, selection and the linked requirement when moving between views. Reset only on request or when a replacement assembly cannot fit. Announce the change. Keep focus visible, restore it on close, support Escape and reduced motion, and provide a text equivalent for every plot and geometry-only selection.
- Use familiar words first and units beside values. Label evidence “Measured in CAD”, “Simulated”, “Estimated”, “Missing” or “Verified by reviewer” as applicable. Never imply physical validation through a green status, successful build, design approval or export.

### Implementation sequence and ownership

| Order | Owner and files | Deliverable and exit condition |
| --- | --- | --- |
| UX0 · Baseline | Product and verification, [Studio](../src/mango/web/), [terminal](../src/mango/ui.py) | Capture the existing task paths, default screenshots, keyboard steps, time and misunderstandings for all three Doodle fixtures. Preserve these before changing defaults. **Implemented** for task paths, screenshots, controls and keyboard steps ([results](milestones/M3.3.md#baseline-and-results)). Time and misunderstandings need the participant sessions below. |
| UX1 · Shared result | Engineering core, [runner](../src/mango/runner.py), [Studio service](../src/mango/studio.py), [report writer](../.agents/skills/mango/scripts/mango.py) | Define a small read-only summary derived from existing evidence. Return the same priority finding, revision and allowed actions across surfaces. Test pending, missing, failed, ready, approved and stale snapshots. **Implemented** in [decision.py](../.agents/skills/mango/scripts/decision.py) for the terminal, Studio, `review.md` and the portable viewer. |
| UX2 · W1.1 and terminal | Product engineering, [browser client](../src/mango/web/studio.js), [viewport](../src/mango/web/viewport.js), [terminal styles](../src/mango/studio.tcss) | Ship the simpler default workspace, contextual inspection and compact terminal output together. Retain a route to every existing action. Prove keyboard and touch parity and pass the review tasks below before adding write controls. **Implemented.** Layout, keyboard, touch and claim-to-source checks pass on all three fixtures with [studio_check.py](../tools/studio_check.py). The participant tasks below have not been run. |
| UX3 · W2 | Workflow and browser leads, [job contract](milestones/W2.md) | Implemented in managed workspaces. Verify signed-in generation, cancellation and revision with each supported CLI. Measure participant success with the first model and first change. |
| UX4 · W3 and W4 | Verification and release leads | Link a failure to its evidence, compare versions and approve an exact candidate. A stale, interrupted or failed run cannot receive approval. Verify the same archive from CLI and browser. |
| UX5 · M4–M6 | Domain and desktop owners | Add new evidence through existing decisions. Repeat the usability tasks on another mechanism and desktop before adding permanent navigation. |

**Shared selection rules.** Use a pure function of candidate identity, request state, freshness, requirements, checks, available artifacts and surface capabilities. Return the current state, one leading finding with requirement and part references, up to three summary facts, ordered actions and evidence links. Each fact carries a value, unit, evidence classification and source artifact where available. Keep raw files authoritative. Use the same decision data for terminal and browser wording. Derive legacy summaries at read time without rewriting approved manifests.

Resolve stale or interrupted state first. For a valid current result, prioritize failed explicit requirements, then unresolved evidence that could overturn a requirement, then other manual checks, then passed goals. Group repeated symptoms by requirement and part. Break ties in brief order, then stable check ID. Include the count and path to all remaining findings. If relevance is unknown, say so and show the original check. A summary cannot hide a failure, infer a pass from a missing file or authorize an action the underlying workflow refuses.

### Usability acceptance

The following targets are proposals. No user study has been completed as part of this plan. Run the baseline before setting release thresholds. For the first round recruit five people new to Mango, including hobbyists, and three people who review engineering designs. Use the same saved evidence and scripted provider for both versions. Alternate the order of equivalent tasks. Give the person the goal without naming the control. Record where they hesitate before offering help.

| Task | Initial target |
| --- | --- |
| Start offline from a clean launch | At least 4 of 5 newcomers start Doodle in 20 seconds without signing in or reading setup docs. |
| Understand the first result | At least 4 of 5 identify the square goal, the simulated outcome and the main uncertainty within 30 seconds of display. |
| Inspect a part and return | At least 4 of 5 find a motor, isolate it and restore the assembly in 45 seconds without losing the previous camera context. |
| Understand cost and balance | All reviewers can reach the source behind a price and a mass in two actions from the claim. Nobody mistakes an incomplete subtotal for a total or the nominal margin for proof of stability. |
| Recover and revise in W2–W3 | At least 4 of 5 recover an interrupted job, correct a failed requirement and locate the changed value without retyping the brief. Zero duplicate jobs or silently changed targets. |
| Hand off in W4 | All reviewers select the intended revision, describe the unresolved evidence and identify the approved bundle. Zero stale approvals or mistaken draft exports. |

Measure active time separately from provider and CAD waiting time. Record median time, completion without help, unnecessary backtracks, prompts re-entered and critical misunderstandings. Compare like tasks with the baseline. Target a 25% reduction in median active time for inspection and revision with no loss of accuracy. Treat these small samples as formative. Any mistaken approval, hidden failure or misread cost or stability claim requires correction and a repeat of that task. Keep observations local and anonymized. Do not collect prompts, files or account data by default.

For every UI change, exercise desktop widths 1440 and 1024, tablet 768, phone 390 and 320, 200% zoom, keyboard only, reduced motion, no color, and terminal sizes 80 × 24 and 60 × 18. Capture default, selection, interruption, failure and review states where supported. Check that the principal action is reachable without horizontal scrolling, primary controls stay within budget, selected evidence matches the visible revision and closing a detail restores focus. Keep automated checks local while hosted CI is paused.

## 2. Architecture and change map

The terminal and skill share one build pipeline. Keep engineering decisions in the workflow and verifier so the TUI, plain CLI and skill report the same result.

| If changing… | Start in | Check alongside |
| --- | --- | --- |
| Browser creation and recovery | [Composer](../src/mango/web/composer.js), [transport](../src/mango/studio_jobs.py), [jobs](../src/mango/jobs.py), [design adapter](../src/mango/design_jobs.py) | [HTTP and reopening](../tests/test_studio_jobs.py), [provider checkpoints](../tests/test_design_jobs.py), [Doodle](../tests/test_doodle_jobs.py) |
| Motion records and coordinate frames | [Simulator](../.agents/skills/mango/scripts/simulate.py), [preview export](../.agents/skills/mango/scripts/preview.py), [viewport](../src/mango/web/viewport.js) | [Motion](../tests/test_motion.py), [simulation](../tests/test_simulate.py), [artifact checks](../tests/test_web_studio.py) |
| Browser review and local session | [Studio service](../src/mango/studio.py), [browser client](../src/mango/web/), [shared renderer](../.agents/skills/mango/scripts/raster.js) | [Studio tests](../tests/test_web_studio.py), portable preview, [studio_check.py](../tools/studio_check.py) and [usability acceptance](#usability-acceptance) |
| Result state, leading finding, summary facts and actions | [decision.py](../.agents/skills/mango/scripts/decision.py), `summarize` in [runner.py](../src/mango/runner.py) | [Decision tests](../tests/test_decision.py), terminal and Studio wording |
| Commands, flags, project lookup | [cli.py](../src/mango/cli.py) | [CLI tests](../tests/test_cli.py), redirected stdin and exit codes |
| Controller contract, transitions, driver signals and replay | [control.py](../src/mango/control.py), [virtual_controller.py](../src/mango/virtual_controller.py), [control_replay.py](../src/mango/control_replay.py) | [Controller tests](../tests/test_control.py) with hand-written traces, [drive_matrix.py](../tools/drive_matrix.py) on real CAD |
| Firmware generation, board binding and builds | [firmware.py](../src/mango/firmware.py), [firmware_build.py](../src/mango/firmware_build.py), [C templates and board facts](../src/mango/firmware_templates) | [Firmware tests](../tests/test_firmware.py) for parity, binding, folder safety and missing tools, the same matrix |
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

1. The CLI uses `workflow.begin`. Studio uses `Jobs.submit` and the design adapter under the existing writer lock. Both paths share request preparation. Mango reserves a project and saves the request, intent, provider, three attempts and empty acceptance criteria in `.mango.json` (format 1). The phase is `design`, `publish`, `build`, `demo` or `done`. Every writer holds `.mango/lock`. A completed session may still await approval.
2. The adapter sends the brief, the [provider contract](../src/mango/contract.md), the geometry instructions, the current design, any component records without reviewers' names, and any repair evidence, with local paths redacted, through stdin. The reply has exactly `plan`, `geometry` and `guide`. Each reply uses one of three attempts for the request, across restarts. The first valid plan freezes the acceptance criteria.
3. Mango first saves the validated reply in the session (phase `publish`), then writes `intent.txt`, `plan.json` (format 3), `guide.md`, `extras/geometry.json` (format 1) and the bundled compiler as `model.py`. A resume finishes an interrupted save, but refuses to overwrite a file edited in between. The session records the compiler digest. A model is replaceable if its digest matches that record, the bundled compiler or a released one. Any other `model.py` is custom, and revising it creates a separate project.
4. The helper snapshots inputs, including any `components.json`, into `runs/NNN/source/`, executes synthesis separately and verifies `assembly.step`. It replays any motion commands and checks any component records. A successful run includes `report.json`, `review.md`, `BOM.csv`, `preview.html`, `manifest.json`, the replay's files and STLs for designated print parts. A failed run may contain only a report and partial evidence. It writes `attempt.json` instead of a manifest, listing the hash of every file it kept, and never becomes a candidate. The helper builds in `runs/.staging/NNN` and renames the folder into place once every file matches that record, so an interrupted build never leaves a numbered run.
5. The candidate ID combines the run number and the first 12 hexadecimal characters of the SHA-256 digest of the manifest. Approval rechecks the latest run, original sources and archived bytes, then creates `releases/vNNN.zip` with `approval.json`. Never modify an approved run to add new evidence.

**Change hazards.** The provider contract and the skill's project contract share one example plan, and a test keeps them identical. The browser for project history and the helper independently compute candidate validity. The terminal and Studio take result wording and action order from `decision.py`, so change them there rather than in one surface. The wheel remaps skill and demo directories, and the smoke test lists every runtime resource. Changing a released compiler requires adding its digest to `LEGACY_COMPILERS`. Changing a format requires a version increase, a legacy reader and a fixture made by the released code.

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

**Interactive component changes implemented for Doodle Drive and Power.** Use `mango studio --cad-dir PATH --power` with [both driver models](milestones/M3.2.md#change-motor-drivers-in-studio). The selected driver determines the STEP, dimensions, control scheme, logic supply, electrical checks and BOM. A driver change preserves requirements and wheel commands. A motor change recalculates encoder commands against the same target.

The [last full CI run](https://github.com/keivalya/mango/actions/runs/49151862493) passed on commit `6a09779`. Keep checks local and use `[skip ci]` on the head commit. A through D-1 are merged. D-2 and E have local evidence below.

#### M3.2A Project interfaces

**Outcome.** A project defines where a component fits and what signals it needs. The catalog describes the purchased part. Changing the selected part leaves the user's brief and acceptance limits intact.

- Start with `src/mango/reference_drive.py`, `drive.py` and `drive.json`. Extract the existing Doodle slot into a fixture with a stable instance ID, coordinate frame, mounting datum, usable volume in mm, allowed rotations, clearances and signal roles. Keep board dimensions, STEP fingerprint, terminal functions and voltage limits with the SKU.
- Preserve the known 2130 and 2135 placements. Derive both from the same deck center at (29.35, 24.16) mm. A board center is not sufficient evidence of mounting hole alignment. Record missing mounting data as unverified.
- Load old plans without rewriting them. Offer changes only for declared slots or the existing Doodle adapter. Reject duplicate IDs, incompatible units and unknown revisions before creating a job.

**Exit.** Table-driven tests reproduce both board origins and all existing pin assignments. Rename the fixture and its instances to prove resolution is independent of the project name. An old project still opens read-only when no slot is available.

**Status · implemented on branch `m3.2a-interfaces`.** See [Project interfaces](milestones/M3.2.md#project-interfaces) for the format and evidence. [interfaces.py](../src/mango/interfaces.py) validates format 1 and resolves a catalog part into a slot. The Doodle slot lives in [doodle_interfaces.json](../src/mango/doodle_interfaces.json), and terminal roles live with each SKU in [drive.json](../src/mango/drive.json). The generator, Studio session and Doodle adapter take the origin, driver pins and offered boards from the resolver. Generated inputs for all eight combinations match `5d807e3` byte for byte. A real-CAD Doodle Power workspace made before the change swapped to 2135 and back with no failed checks. Still open:

- Mounting holes are unrecorded for both boards, so placement stays unverified.
- The original 2130 plan relied on the default placement. M3.2E adds explicit placement and clearance for fresh projects.
- The netlist template in the skill still names the two boards. M3.2B now generates project nets from the resolved roles. The checker keeps the template as its reference.
- The proposal reader accepts a reviewed `source/extras/interfaces.json`. The optional circuit group now supplies it on generated projects.

#### M3.2B Compatibility and placement

**Outcome.** Before rebuilding, show whether the chosen part fits and explain the first issue the user can act on.

1. Resolve a proposed selection against an immutable base run. Return the proposed transform, pin map, affected outputs and findings with requirement IDs. Keep this calculation independent of Studio, file writes and network access.
2. Evaluate allowed orientations in a stable order. Check bounds, connector access where known and required separation. Verify the rebuilt solids independently against the plan. Distinguish an unavailable measurement from a measured collision.
3. Match electrical roles before assigning pins. Preserve existing valid connections. Check supply ranges, shared returns, control mode and exclusive GPIO use. Generate CSV and SVG from the same resolved netlist.
4. Add a deliberately incompatible test fixture. An oversized board, a missing logic rail and a duplicated GPIO must each fail independently. Offer a compatible alternative only if it passes the same checks.

**Exit.** Repeating a proposal yields the same result. A rejected proposal leaves inputs, history, selected run and approval unchanged. A geometry failure after regeneration remains inspectable as a failed attempt.

**Status · implemented on branch `m3.2b-compatibility`.** See [Compatibility before rebuilding](milestones/M3.2.md#compatibility-before-rebuilding) for the checks and evidence. [proposal.py](../src/mango/proposal.py) checks a catalog board against the base run, verified against its manifest. It returns the transform, pin map, changed nets, affected outputs and findings tagged R2. The Doodle generator writes its netlist through the same rewiring, and generated inputs for all eight combinations are unchanged. Studio checks the selected board before offering **Change driver**. The adapter refuses a blocked change before creating a job. On real CAD the predicted driver gap matched the rebuilt solids for both boards. Still open:

- Connector positions and mounting holes are unrecorded, so those two checks stay unavailable.
- Separation compares bounding boxes. A board whose box is too close is refused even if its solid would clear.
- Proposals cover the Doodle driver slot and, since M3.2D, the motor pair. Generated projects with declared driver slots now use the same compatibility checks.

#### M3.2C Rebuild and recovery

**Outcome.** One edit produces one coherent candidate. Begin with full regeneration. Introduce caching only after proving parity with a clean build.

| Change | Recompute and verify | Preserve |
| --- | --- | --- |
| Driver | Placement, assembly, clearance, wiring, electrical limits, mass, energy, preview and BOM | Motor selection, wheel commands, target and tolerance |
| Motor pair | Fit, feedback scale, commands, loads, trajectory, power, mass, preview and BOM | Driver selection, target path and user constraints |
| Price only | Regional quote, quantity reconciliation and cost comparison | Geometry, wiring and motion fingerprints |

Record the base run, requirement digest, selected SKUs and model hashes with the job. Check the base again under the project lock. Stage generated files, verify the manifest and publish once. A retry after interruption must converge on the same selection. Refuse to overwrite external edits. An undo creates a fresh candidate and keeps previous approvals attached to their exact runs.

**Exit.** Change driver, change motors, undo motors, then undo driver. Compare each result to a fresh build with the same inputs. Ignore timestamps and run IDs only. Test a stale second tab, a corrupted STEP, cancellation during generation and reopening after a partial write. An approved ZIP must contain only the selected geometry and matching wiring.

**Status · merged in #37.** See [Rebuild and recovery](milestones/M3.2.md#rebuild-and-recovery). The session records each change with its base candidate, a requirement digest, the selected motor, driver and power profile, and the STEP hashes. Under the project lock the Doodle adapter checks the inputs, the base and what the change must preserve, and checks again before its first write. The CAD helper builds in `runs/.staging` and publishes a run with one rename once its files match their record. An interrupted change resumes to the same selection. An undo rebuilds the earlier selection as a new run and leaves approvals on their runs. A failed change keeps its base as the candidate, so Studio offers **Undo change** and accepts another change. On real CAD, [change_parity.py](../tools/change_parity.py) changed the driver, changed the motors, undid both and resumed a stopped change. Each run matched a fresh build of its selection, apart from timestamps, IDs and STEP colour-style order, and the approved ZIP held only the selected geometry with matching wiring. Still open:

- Price-only changes have no job yet. Only the read-only BOM comparison exists.
- Closed in M3.2D: Studio now offers **Compare** and **Undo change** after a successful change too.
- Closed in M3.2E. A missing `drive_version` selects legacy inputs. Preserve serialized field order because manifests hash the original bytes.
- Every change rebuilds everything, about 63 s here. Add caching only after timing each stage, and keep `tools/change_parity.py` passing.

#### M3.2D Studio and prompt-created projects

**Status · D-1 merged in #38.** See [Change from the model](milestones/M3.2.md#change-from-the-model). On a managed Doodle Drive or Power model, selecting the driver board or a motor lists each catalog alternative with its pre-build check and one change button. Motor pairs now have their own check of fit, channel current, motor voltage, speed and loads, and the adapter refuses a blocked pair before creating a job. **Explore parts** accepts a part number or a short request for a smaller driver or faster or slower motors. It matches only available parts, asks when several match and opens the same check. The run being replaced stays on screen during a rebuild, also after a reopen, and the camera carries across versions. A successful change offers **Compare** and **Undo change**. A tab overtaken by another client is refused before any job and offers **Refresh**. Scripted real-CAD runs by pointer and keyboard at 1440 px and by touch at 390 px passed every step, including a reopen mid-build and the stale tab. Still open:

- The exit needs a first-time reviewer. Record their action count, build wait and any help separately from the scripted baseline.
- Live provider trials and the first-time reviewer session remain open. The scripted fixture uses a recorded reply.

**D-1 follow-up.** Studio distinguishes changed files, unavailable driver models, blocked proposals and stale candidates using short conflict codes. The response excludes exception detail and local paths. Motor proposals and preservation checks stream the preview hash without decoding its triangles. Driver clearance checks still read measured geometry.

**D-2 · inspection cart and project-owned interfaces**

1. **Inspection cart implemented locally.** The [offline fixture](milestones/M3.2.md#inspection-cart) combines a recorded design, a non-Doodle driver slot and synthetic electrical evidence in one response. The build publishes a real STEP assembly of clearance envelopes, proposed wiring and quantities. The reviewed run supplies the entire subsequent proposal.
2. **Versioned input group implemented locally.** [Circuit validation](../src/mango/circuit.py) binds components, project-v1 nets and driver interfaces together. Generated records cannot claim human verification. Supply limits use normalized voltage units. The build reports endpoint connectivity separately from outstanding load and signal checks. The existing Doodle profiles retain their own power analyses.
3. **Revision and recovery implemented locally.** An omitted group preserves existing managed wiring. A revision can explicitly retire the group when its driver parts are gone. A digest mismatch protects external edits and hand-authored records. [Regression tests](../tests/test_inspection_cart.py) exercise interrupted publication after each circuit file, revision context, removal, malformed replies and an edited snapshot. Live provider behavior still needs a separate trial.
4. **Apply and compare implemented locally.** [Board changes](../src/mango/board_change.py) use the reviewed slot, measured bounds, circuit and recipe. The carrier stays centered on the same mounting face. Its dimensions, rotation, terminal assignments, catalog properties and evidence change together. The job service checks the candidate before accepting work. [Fresh-build comparisons](../tests/test_board_change.py) cover the replacement, undo, stale submissions, external edits, approval and the exact ZIP contents.
5. **Studio enabled for eligible drivers.** The inspection cart completed selection on a 390 px touch viewport and a typed request at 1440 px, followed by a checked swap, 3D comparison, reload and undo. The only provider call in each journey was the initial recorded reply. Other parts retain the normal conversational edit action. One successful local change can be undone until another revision supersedes it.

**Open usability check.** Repeat with a first-time reviewer and a live design provider. Capture missing or malformed slot declarations and compare the result with the recorded cart. Keep complex custom geometry and arbitrary component families outside the picker until they have their own independent placement and parity checks.

**Focused checks.** Run `node --test tests/drive.test.mjs tests/motion.test.mjs` and the Python interface, proposal and rebuild tests. Repeat the [real-CAD Studio runs](milestones/M3.2.md#change-from-the-model) after changing the part panel, the change card or the session's pending change.

**Outcome.** Select a part in 3D, see a short consequence and choose **Change**. Keep the previous model visible during a rebuild. Offer **Compare** and **Undo** on success. Put pin tables, sources and reports behind details.

- Route typed requests and the picker through the same proposal. Resolve ambiguous references with one choice. Never silently relax a requirement or replace an unrelated part.
- Retain the inspection cart as a second fixture with a different deck origin and controller pin layout. Use recorded replies for offline tests. Check that unsupported designs still support ordinary review and conversational revisions.
- At 390 px and desktop width, use touch and keyboard to select, compare and recover. Keep the same camera across versions. For a blocked change, show one concrete reason and a way back to the current robot.

**Exit.** A first-time reviewer can identify the changed part, explain the consequence and return to the previous design without reading a diagnostic log. Record action count, time waiting for the build and any help required separately.

#### M3.2E Evidence for M4

**Local software verification.** The [matrix and reproduction steps](milestones/M3.2.md#local-drive-matrix) cover two motor pairs, two boards and both power profiles. Each run compares the original brief, build volume and complete target with the saved plan, then reads back the exported assembly, circuit, trajectory and parts lists. The original Doodle is a negative control. The inspection cart exercises swap and undo on a second project.

- Both boards now have a measured driver-to-controller gap. The 2130 sits exactly at the 3.5 mm minimum. Review tolerances before making fit claims.
- New Power runs derive mass and yaw radius from the same balance estimate. Legacy projects retain their original inputs on rebuild and undo.
- M4 starts with the [virtual controller cases](milestones/M3.2.md#virtual-controller-cases). Verify output timing, direction changes, stop and fault handling against each board’s signal mapping. Physical wiring, fabrication and operation stay deferred.

**Local check per change.** Run the relevant test file first. Add a regression for each new rejection. Run the full matrix only at the milestone boundary.

```sh
uv run --frozen python -m unittest discover -s tests -p test_interfaces.py
uv run --frozen python -m unittest discover -s tests -p test_proposal.py
uv run --frozen python -m unittest discover -s tests -p test_drive.py
uv run --frozen python -m unittest discover -s tests -p test_rebuild.py
uv run --frozen python -m unittest discover -s tests -p test_electronics.py
uv run --frozen python -m unittest discover -s tests -p test_studio_jobs.py
```

#### Existing evidence and remaining analysis

**Owner:** engineering core. **First fixture implemented.** Original Doodle still fails the reference drive comparison. [Doodle Drive](milestones/M3.2.md) passes it using separate motor, driver and controller records and 358.32 counts per turn. The geometry checks cover static interference and marker clearance. Hub engagement, mounting points, cable paths and swept clearances still need independent checks.

1. Split the catalog from project selection. Store manufacturer, exact orderable number, variant, revision, source date, units, tolerances, model fingerprint and redistribution terms. Record supplier region, price, currency and quotation date independently. Missing prices stay unpriced. Prefer documented parts with accessible drawings and alternatives. Verify actual availability before claiming it.
2. **Reference profile implemented.** Doodle Drive v1 checks instance pins, motor channels, return continuity and nominal domains. One netlist generates CSV and SVG. Local tests cover duplicate GPIO, supply overvoltage, incompatible logic and missing sources. Doodle Power adds a boost stage, an output interval and a direct controller branch. Next generalize signal thresholds, bus sharing and rail topology beyond the two profiles. Keep the existing conflict tests as regression cases.
3. [Doodle Power](milestones/M3.2.md#doodle-power) includes converter losses and pack current for no-load, partial-load and stall scenarios. The [motion energy study](milestones/M3.2.md#motion-energy) adds independent ramped phases, per-wheel torque and speed, current, energy and repeated-cycle runtime estimates. The [balance study](milestones/M3.2.md#static-balance) now estimates the centre of mass and yaw inertia from exported solids and explicit mass assumptions. Separate measured inputs from scenario ranges. Record formula, unit, inputs and source for each result. No unsupported assumption may yield a pass.
4. **[BOM comparison implemented](milestones/M3.2.md#costs-and-substitutions).** Component-backed runs reconcile instances, off-model supplies and tools. The CLI compares known subtotals and shows unpriced lines and suggested rechecks. Next extend the read-only comparison to proposed edits within one project and compute an invalidation list from actual dependencies. A motor edit invalidates mounting, netlist, loads, encoder conversion, firmware, simulation, renders and BOM.
5. Move comparison logic into pure functions returning typed results. Keep CLI parsing, provider I/O, STEP loading and report rendering at boundaries. Add a versioned analysis artifact to the candidate manifest. Hold user constraints fixed across repairs.

**Exit test.** Rebuild both fixtures from a clean wheel without network access. Verify the original mismatch, then independently reproduce one current calculation, one dimensional check and one trajectory on the variant. Break a pin assignment and require a diagnostic that links the exact component, net and requirement. Replacing a part must leave the earlier candidate intact.

### Development order after W3.1

| Order | User outcome | Evidence required to move on |
| --- | --- | --- |
| Maintain · Studio review | Return to a project and see new work in History without losing the selected run. | Review and History agree on the candidate. A bad receipt cannot confer approval. Keep these as regression tests. |
| Validate · [W2 browser jobs](milestones/W2.md) | Describe a robot, stop or resume work and review a revision in one browser session. | A local Doodle run survives a disconnect without duplicating work. The terminal and browser agree on the resulting candidate and findings. |
| Regression · M3.2 | Trace a motor or board from the assembly to a specific purchasable part, its ratings and source. | Doodle fixtures expose missing ratings and incompatible interfaces. Carry stable part IDs into W3 and M4. |
| Implemented · W4, with W3.2 comparisons | Find the cause of a failed check, revise the affected part and approve the reviewed version. | A failing trace selects the right part. A stale tab cannot approve a newer candidate. Compare the exported archive with the terminal result. |
| M4 then M5 | Exercise firmware in simulation and reproduce a digital release. | Replay a known failure and its fix from a clean checkout. Report simulated and unverified claims separately. |
| M6 | Open the same project in a desktop app using local sign-in. | Reuse the job contract and artifact checks across supported platforms. Keep credentials outside project files and browser data. |

Keep manufacturing and physical testing outside this sequence. A digital release records the evidence available in software. Revisit hardware scope separately after M5.

### M3.3 · Browser workspace through W3.1

**Owner:** product and application engineering. See the [Studio handoff](milestones/M3.3.md) for commands, local API and acceptance checks. The first interactive release depends on stable project, job and evidence interfaces. Use a thin local Python service and a typed browser client. Keep the terminal and browser on the same build and review functions.

- **W1 — Open a project, shipped.** The read-only local workspace serves recorded runs, actual preview meshes, an inspector, checks, saved costs and selected exports. Preserve the existing offline viewer, keyboard controls and STEP access.
- **W1.1 — Shared review, implemented.** Studio, the terminal, the offline viewer and `review.md` share decision data. The [original baseline](milestones/M3.3.md) records the earlier interface. Use the [current guide](GUIDE.md) for control names.
- **W2 — Browser design, implemented for managed workspaces.** The [W2 notes](milestones/W2.md) cover the journal, routes, session boundaries and recovery tests. Progress covers planning, CAD and repair. Separate electronics and verification events remain open. Preserve the read-only path for existing folders.
- **W3.1 — [Change and compare a part](GUIDE.md#change-one-part), implemented.** Managed revisions accept a stable part ID with the displayed candidate. The service checks both under the writer lock, resolves the name from the plan and includes the ID in duplicate-request checks. Conversation retains the target. Compare centers matching preview meshes at a common scale and reports axis-aligned dimensions rounded to 0.01 mm. A missing ID gives an explicit unavailable result. These are preview measurements, not fit verification. A scripted provider and real CAD exercised the 75 to 70 mm plate change, invalid parts, stale candidates and reopening. Browser checks covered part selection, switching versions, focus return and draft recovery.
- **W3.2 — Investigate failures, core complete.** [Motion playback](GUIDE.md#what-mango-checks) of saved runs, [failed-run review](GUIDE.md#design-in-the-browser), the first failing pose and [correction from a failure](GUIDE.md#correct-a-failure) are implemented. Still to come: link mesh, feature, BOM line, pin, check and trace by stable ID, and compare revisions using geometry overlays, dimension deltas, signal changes, price and code diffs.
- **W4 — Review and export, merged.** [Approval handoff](milestones/M3.3.md#w4--approval-and-export). Inspect assumptions and open checks. Approval is explicit and bound to the displayed candidate. Downloading a draft never approves it. Project paths stay read-only.

**Exit test.** With a scripted provider, create a project, disconnect during generation, reconnect, select a collision, request a fix, replay and export. Compare the candidate and measurements with CLI status. Cover simultaneous tabs, hostile filenames, inaccessible resources, missing WebGL and offline viewing. Inspect 1440, 1024, 768 and 390 px layouts. Run the [usability acceptance tasks](#usability-acceptance) for each supported state. Require zero unnoticed stale approvals.

### W3.2 Motion playback and failure inspection

**First deliverable** · Open a completed Doodle run, choose **Play motion** from Review and scrub to the final corner. The displayed tool position must agree with the saved trace. No provider call, rebuild or project write should occur. Keep the normal 3D workspace unchanged for designs without motion.

**Status** · Steps 1–6 and the first deliverable are implemented. The Studio handoff describes the [motion route and placement rule](milestones/M3.3.md#motion-playback), [failed runs](milestones/M3.3.md#failed-runs), [the first failing pose](milestones/M3.3.md#first-failing-pose) and [correction from a failure](milestones/M3.3.md#correction-from-a-failure). The acceptance matrix below is not yet complete at 1024 and 768 px or for version switches mid-load.

#### Implementation order

1. **Recorded motion contract · simulation and service owners. Implemented.** Add a fixture test in [test_web_studio.py](../tests/test_web_studio.py) before adding UI. Use the existing `Simulation.record`, `Simulation.write` and `trace` formats. A proposed read-only `RUN/motion` route must pin the run, verify artifact hashes and cross-check recorded inputs against the saved plan and STEP. Validate supported format, finite coordinates, ordered times, duration, sample count and optional tool and joint columns. Reject excessive input before decoding. Return the units and available channels explicitly. Serve data only. Do not execute project code or embed saved SVG or HTML.
2. **Coordinate frames · CAD and simulation owners. Implemented.** New previews record `origin_mm`. The preview exporter subtracts the assembly center from mesh points. Existing previews omit that offset. Record the transform for new exports and map the assembly frame, drive reference, joint axes and tool position into a common frame. Check a nonzero starting heading and an off-center tool. For older runs with insufficient data, show only supported path evidence. Never guess a pivot or rewrite an approved run.
3. **Playback · browser owner. Implemented.** Add an on-demand mode with Play or Pause, a keyboard-accessible time slider and Back. Start paused. Derive time from elapsed playback time, interpolate between samples and render from immutable source vertices. Pause on tab hide, stop at the end and cancel pending work on exit or version switch. Preserve the camera and restore selected parts when leaving. Show requested and simulated paths with distinct line styles. Keep assumptions and raw measurements in Review.
4. **Failure evidence · verification owner. Implemented.** The build helper writes `manifest.json` only on successful verification, and Studio discovers candidates through it. A failed build now writes `attempt.json` (format 1): the run, its status and the hash of every file it kept. Studio lists it apart from candidates and checks each file it serves against that record. It stays outside candidate discovery, approval and release. Missing geometry permits a diagnostic summary only. The previous successful assembly stays open and is identified as previous.
5. **First failing pose · simulation and browser owners. Implemented.** Each failing motion check records `failure` in `simulation.json`: the measure, parts, observed value, limit and unit, and the exact pose as one more trace row. Studio opens the earliest one from **Show the failure**. Use the earliest timed failure from recorded metrics, following `Simulation.failure()`. Preserve the check ID, affected part IDs, threshold and observed value. A refined failure can fall between CSV samples. Store the exact pose when available or clearly label a sampled approximation. Never substitute the worst deviation for first failure. Untimed checks open their evidence without a timeline marker.
6. **Correction and comparison · workflow owner. Implemented.** A correction can name the failed run's attempt ID, one failed check and one part it names. The service rechecks them under the writer lock and sends the recorded failure as the repair diagnostic. Offer a targeted correction only when the selected failure maps to the active request and part. Recheck attempt identity under the writer lock. Keep original acceptance limits through repair. Show the new result beside the earlier evidence and verify that both remain accessible after reopening. A failed attempt must never supply a revision base candidate.

#### Local acceptance matrix

| Exercise | Required result |
| --- | --- |
| Doodle square with a pen | Start, corner and end positions agree with recorded samples to the precision stored. Orbit, pause, scrub and replay do not accumulate drift. |
| Static project, older preview or missing channel | Static review still works. Unavailable motion controls stay hidden. No invented motion or success result. |
| Altered trace, wrong input digest, nonfinite sample or unsupported format | Refuse the affected playback, preserve valid evidence and offer a clear recovery action. |
| Collision, joint limit, path error and an untimed failure | The earliest supported failure points to the correct check and part. No failed run is approvable. Verify one between-sample failure explicitly. |
| Switch versions mid-load, refresh, disconnect and return | No stale frame, mixed candidate, duplicated request or background playback. The original camera and selection are restored. |
| Keyboard, touch and reduced motion | Complete the same task at 1440, 1024, 768 and 390 px. No autoplay. Focus returns to the launching control. The path remains distinguishable without color. |

Run focused checks locally as each slice lands. The commands below exercise existing foundations. Add motion route and browser playback coverage before marking this milestone complete.

```sh
uv run --frozen python -m unittest discover -s tests -p 'test_simulate.py'
uv run --frozen python -m unittest discover -s tests -p 'test_motion.py'
uv run --frozen python -m unittest discover -s tests -p 'test_web_studio.py'
uv run --frozen python -m unittest discover -s tests -p 'test*jobs.py'
uv run --frozen python tools/studio_check.py PROJECT --tasks --out DIR  # includes keyboard playback
uv run --frozen python tools/studio_journey.py --out DIR  # scripted create, failure, correction, compare and reload
```

**Exit and rollback.** Save the fixture revision, input hashes, expected and observed poses, first failure time, browser sizes and test results. Require agreement with the simulator and zero accidental approvals. If playback proves unreliable, remove its entry point and route, retain all saved evidence and leave static review and terminal recovery available. Follow with cross-domain part links and assembly, signal, price and code comparisons. W4 owns explicit browser approval.

### Delivery standards for M4 through M6

Treat the steps below as proposed work. Land one observable behavior per change. Each handoff must say which step passed, which evidence is simulated and which assumptions remain open.

1. **Start with a failing example.** Write the expected user outcome, original constraint and shortest reproduction. Pair a positive fixture with one that changes a single input. Derive expected answers independently of the code under test. Keep licensed files, credentials and generated projects outside the repository.
2. **Separate calculation from delivery.** Put deterministic validation and transformations beside the owning domain code. Keep process execution, persistence and cancellation in adapters. Route Studio and terminal actions through the same job and candidate checks. Views render results without recomputing engineering verdicts.
3. **Preserve saved work.** Specify schema version, units, coordinate frame, time base, provenance and unknown-value behavior. Test old reads, new writes, interrupted writes and undo. Stage outputs before publication. Reopen the result through the normal reader and verify every referenced digest. Document rollback before changing a persisted format.
4. **Keep the robot visible.** Give each state one heading, one primary action and at most three other visible actions. Keep the camera, selection and keyboard focus across updates. Use existing type, spacing, surfaces and status colors. Show one plain-language consequence next to the affected part. Keep diagnostics, units tables and logs in details. Never use color as the only signal.
5. **Review the actual interaction.** Record the same task at 1440 and 390 px, then apply the [accessibility checks](#usability-acceptance). Include empty, working, failed, stale and restored states. Test the terminal with narrow output and no color. Report user actions separately from build time. Compare cold and warm elapsed time and peak memory on the same fixture and machine before claiming a speedup.

### M4 · Firmware and software-in-the-loop

**Owner:** control software. Begin host behavior tests with M3.2. Bind a specific supported board model only when its real pin and peripheral definitions are recorded.

1. Compile a constrained behavior graph into a deterministic controller with a virtual clock, sensor inputs and actuator outputs. Include startup, idle, execution, cancellation, restart and fault handling. Generate editable source, pin mappings, dependency lock and build instructions from reviewed templates.
2. Run a host build and an isolated cross-compile using pinned tools. Store compiler identity, source digest, binary size and diagnostics. Never flash a device. Test replay with quantized encoders, jitter, lost events, timeouts and reversed polarity.
3. Feed controller outputs into the simulated plant and simulated sensors back into the controller. Compare against independent target traces. Retain the simple kinematic model as an oracle. Add slip, friction, actuator limits and load sensitivity with recorded seeds and a timestep convergence study.
4. Expose the source, compile results, plots and first divergence in the browser. Tie every plot to a run digest. Add an articulated flag mechanism as a second fixture to prevent rover-specific assumptions.

**Exit test.** A clean host reproduces a nominal trace and a fault trace per fixture. A 60 mm stroke must fail a 50 mm target. A mid-sweep obstacle must fail even with clear endpoints. The compiled controller enters its specified fault state on sensor loss. Neither provider nor device access is needed to replay the evidence.

#### M4A First delivery

Start in [reference_drive.py](../src/mango/reference_drive.py), [the matrix audit](../tools/drive_matrix.py) and the [signal map](milestones/M3.2.md#virtual-controller-cases). Read the saved plan and netlist from one verified candidate. Keep the controller independent of the Studio session and catalog defaults.

- Define a versioned input record with candidate digest, command intervals, signed counts, encoder scale, resolved signal roles, tick duration and fault policy. Reject duplicate channels, unknown modes, overlapping intervals and nonpositive tick durations. Leave the reviewed project untouched on rejection.
- Implement a pure transition function from prior state, tick and sensor sample to next state and logical outputs. Use integer time and specify boundary ordering. A fault takes priority over a command at the same tick. Reset returns to idle and requires an explicit start. Never use wall time or connected devices.
- Save a small trace fixture with tick, state, requested travel, observed counts, logical outputs and fault reason. Write expected rows by hand for startup, forward, stop, reverse, pivot, cancellation, missing feedback and reset. Compare the first differing field and tick. Replay twice in fresh processes and compare canonical trace bytes.
- Start with the 5133/2130 Power case. Check 143 draw and 233 pivot counts, then the 5135 case at 246 and 401. Switch drivers without changing requested travel. Assert the resolved control roles change. A Drive run with unknown supply may demonstrate logic only. Record that limitation in the result.

**Status · implemented on branch `m4a-virtual-controller`.** See [M4 notes](milestones/M4.md) for the contract, rules, trace columns and evidence. [control.py](../src/mango/control.py) derives and validates `controller.json` format 1 from a candidate verified against its manifest. [virtual_controller.py](../src/mango/virtual_controller.py) holds the pure `step` and the driver signal layer, with the TI truth tables cited. [control_replay.py](../src/mango/control_replay.py) runs six standard cases against an ideal plant, checks the saved traces and reports the first divergence. `mango control PROJECT [--out DIR]` prints one plain line per case. Motor catalog records now declare terminal roles, so encoder and winding pins are found by role rather than Doodle's names.

- All eight [real-CAD matrix](milestones/M4.md#evidence) builds pass every case. Counts are 143/233 for the 5133 and 246/401 for the 5135. The 2130 runs IN/IN, the 2135 PHASE/ENABLE. Within each motor and profile, swapping the driver leaves every trace column except pin levels identical.
- Hand-written traces cover startup, forward, pivot, stop, fault priority over cancel, a refused start, reset with a simultaneous start, lost feedback and a settle timeout. A renamed robot with remapped GPIO derives the same behavior. Two fresh processes give identical bytes.
- Still open: the plant is ideal and the policy untuned. Rotation sense and encoder phase order are unverified. Drive lacks a motor-supply voltage, so its runs show logic only. Traces are not yet bound to the run manifest, which is M4D.

#### M4B through M4D

| Step | Implementation | Review evidence |
| --- | --- | --- |
| B · Compiled behavior | Generate editable source from the validated contract. Pin the host compiler and dependencies. Build in a temporary directory with bounded time and captured diagnostics. Add a cross-build only for a documented target. | Compare compiled outputs tick by tick with A. Remove a dependency and cancel a build. Preserve the last good candidate and show one actionable error. Record tool versions, flags and digests. |
| C · Closed loop | Advance a separate plant from controller outputs, then sample its encoders for the following tick. Introduce one disturbance at a time. Record seed, time step, limits and sensor delay. | Repeat at half the time step. Explain any verdict change before accepting results. Inject reversed feedback, missed pulses and an obstruction. Check the original target independently and repeat on the articulated fixture. |
| D · Review | Bind trace and compiler artifacts to the run manifest. Reuse playback, comparison and the existing failure selector. Link the first divergence to its pose and part. | Open a failure, scrub, compare a correction and undo. Tamper with the trace and verify playback and approval refuse stale evidence. A legacy run without a trace still opens with existing motion review. |


**M4B status · implemented on branch `m4b-firmware-generation`.** [firmware.py](../src/mango/firmware.py) binds the contract's pins to the Raspberry Pi Pico from the controller's component record and writes the source folder with a digest record. [firmware_build.py](../src/mango/firmware_build.py) compiles a host replayer in a temporary folder and compares every scenario with `control_replay.diverge`, and cross-compiles with Pico SDK 2.3.1 when CMake, the Arm toolchain and the SDK are present. A failed or interrupted build saves nothing and leaves an earlier folder unchanged. See [M4 notes](milestones/M4.md#m4b--firmware-generation-and-compilation).

- All eight real-CAD builds match the virtual controller in every scenario and cross-compile for the Pico without warnings. 125 seeded random scenarios, including reversed encoders and lost counts, match as well. Seven deliberate faults in the C core and harness were each caught.
- The first Pico build found two defects clang had passed: an enum range check GCC rejects, and a harness buffer that could truncate a crowded tick's notes. Both are fixed and tested. Binaries carry no machine paths and rebuild to identical bytes.
- Missing tools produce one list of what to install. Homebrew's `arm-none-eabi-gcc` lacks newlib, and Mango says so.
- Still open: nothing has run on a board. A reversed encoder drives to full scale before the fault, so M4C needs a tracking-error limit.

### M5 · Digital release quality

**Owner:** verification and product. Add scaled image and CAD intake with provenance and explicit data-sharing choices. Produce reproducible orthographic views, dimension overlays, motion playback and an offline review bundle. Distinguish visual meshes from exact measurement geometry. Keep a benchmark set spanning Doodle, an articulated mechanism and a third unfamiliar brief.

Measure first-pass success, bounded repair success, elapsed time, calls, unsupported requirements, false passes, missing BOM evidence and controller divergence. Publish sample sizes and failures. Gate on zero known false passes in required fixtures, no silent loss of user constraints and repeatable offline replay. Require all applicable stages to pass or state exactly what remains unknown. A generic successful CAD build alone cannot claim complete digital validation.

#### M5 delivery order

1. **Input provenance.** Preserve the original file digest, declared units, scale reference and user-confirmed interpretation. Ask for one known dimension when scale is ambiguous. Test inch and millimetre equivalents, missing scale and a malformed file. Verify that no file leaves the machine without an explicit sharing choice.
2. **Review package.** Derive views and dimensions from the same candidate. Cross-check displayed dimensions against STEP. Include requirements, evidence links, BOM unknowns, controller traces, tool versions and redistribution restrictions. Test missing assets, a changed digest and an archive with an unsafe path. Reject incomplete required evidence before approval.
3. **Independent replay.** In a clean offline environment unpack the permitted bundle and recompute checks without a project database. Compare normalized outputs with the approved manifest. Document allowed differences such as timestamps. If licensed inputs must be supplied separately, list their hashes and test the missing-input path.
4. **Benchmark sign-off.** Freeze prompts and expected constraints before trials. Keep the third brief out of template development. Report each attempt including timeouts, retries and unresolved requirements. A known false pass blocks release. Preserve the failed fixture and add a regression before repeating the benchmark.

### M6 · Cross-platform desktop application

**Owner:** desktop and provider integration. Reuse the browser client and local service. Evaluate a packaged webview against a bundled browser using rendering parity, startup, package size and update recovery. Keep provider adapters on the device. Discover installed subscription-backed CLIs, show availability separately from sign-in, launch their supported login flows and honor explicit model selection. Never extract session tokens, copy credential stores or silently switch accounts.

Test macOS, Windows and Linux for missing executables, changed PATH, expired sessions, cancellation, process cleanup, large project paths, offline use and signed update rollback. A desktop-created project must reopen in the terminal with identical evidence, and vice versa. Release per platform only after its install, upgrade, uninstall and project-preservation tests pass.

#### M6 delivery order

1. **Shell comparison.** Run the same packaged Studio scene and large assembly in both shell candidates. Measure cold launch to interactive model, memory, orbit responsiveness and installer size. Check keyboard navigation, file dialogs and high-DPI rendering. Record the choice and rejected tradeoffs before adding platform integrations.
2. **Local session.** Start a per-user service on loopback, authenticate the window, restrict origins and close child processes on exit. Reopen a terminal project and resume a paused job. Launch two windows against the same candidate and verify only one conflicting write succeeds.
3. **Account and project recovery.** Exercise missing, installed, signed-out and expired provider states with fixtures. Show one relevant action per state. Preserve drafts through login, cancellation and restart. Inspect logs, crash reports and exported ZIPs for secrets using fake sentinel values.
4. **Per-platform release.** Install on a clean user account, create and approve a project, upgrade, simulate a failed update, roll back and reopen through the CLI. Compare candidate and archive digests. Capture OS version, architecture, signing status and failures. Mark untested combinations explicitly. Keep the browser path available if desktop packaging fails.

### Deferred decision

Revisit manufacturing only after the software release gates above, separate user direction and an explicit review of remaining physical risks. Do not schedule purchasing, printing, wiring, flashing or motion tests in these milestones.

## 5. Verification and release procedure

### Regression matrix

| When | Procedure | Evidence to keep |
| --- | --- | --- |
| Every change | Run the affected test module, then the complete offline suite. Add a test reproducing each repaired defect. | Test counts, durations, failures and skips |
| Contract or prompt change | Replay fixed valid, malformed, incomplete and contradictory responses. Include a response that attempts to change limits or supply code. | Parsed fields, rejection reasons, call counts and unchanged source hashes |
| CAD or verifier change | Rebuild Doodle. Test touching bodies, volume overlap, a missed cut, rotated print orientation, duplicate instance labels, invalid topology and a changed print bed. | STEP measurements, failed check IDs, print meshes and before/after reports |
| Controller change | Run `test_control.py` and `test_firmware.py`. Update hand-written traces only from the written rules, never by copying new output. Change the C core and the Python controller together. Then rerun the real-CAD matrix with `--verify-only` on existing builds. | First divergence for any changed trace, contract digests, the cross-driver comparison and the firmware core digest |
| Firmware or board change | Run `test_firmware.py`, including the Pico build test where the toolchain exists. Recheck board facts in official documentation and cite them in `targets.json`. Never flash a device. | Compiler and SDK versions, warnings, ELF digest and size, and any binding refusal |
| Terminal change | Use Textual pilot tests and a real terminal at 80 × 24 and 60 × 18. Test keyboard-only operation, resize, no color, cancellation, restore, failed provider login and approval cancellation. Repeat a build with redirected stdout. | Screen captures, exit codes, evidence of terminal restoration and no orphan process |
| User journey or control change | Compare the supported states against the [interaction table](#the-shortest-useful-path). Test keyboard, touch, focus return, stale data and access to evidence. | Before and after task paths, screenshots, timings and unresolved misunderstandings |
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

Repeat in a new `mango studio --provider PROVIDER` session using the same brief. Refresh during the revision, reopen by workspace ID and compare the displayed model with the recorded candidate. Record the CLI and browser results separately.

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
Usability tasks completed, observed friction and remaining access gaps
First task for the next contributor
```

### First assignments

1. **Control software** owns [M4C](#m4b-through-m4d). Start from the [M4B handoff](milestones/M4.md#handoff-to-m4c) and add the physical plant. Change the C core and Python controller together, and keep the firmware parity, GCC and Pico build tests passing.
2. **Verification** runs the commands below from the repository root. The M4B baseline is 324 Python tests, one skipped without the Pico toolchain, and seven JavaScript tests. Repeat the [local CAD matrix](milestones/M3.2.md#reproduce-locally) after catalog, placement, wiring or motion changes. Report missing vendor inputs as a skip.
3. **Studio** repeats the inspection cart swap with a first-time reviewer. Ask them to identify what changed and return to the earlier design. Record help needed and keep the live provider trial separate from scripted evidence.
4. **CAD and electronics** collect documented connector positions and mounting holes. Until then keep those checks unresolved. The 2130 has no spare clearance above the specified minimum.

```sh
python tools/parallel_tests.py -j 4 --durations 3
node --test tests/*.test.mjs
git diff --check
```
