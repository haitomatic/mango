# Mango’s design workflow

The terminal and Studio advance the same request in `.mango.json`. The session records what Mango can safely do next. A numbered run records what Mango actually built and checked. Approval names one specific candidate from those runs.

## Where to make changes

| Responsibility | Code | Local tests |
| --- | --- | --- |
| Choose the next step, handle cancellation and count replies | [workflow.py](../src/mango/workflow.py) | `test_workflow`, `test_integrity` |
| Prepare a prompt, parse a reply, keep requirements fixed during repair | [design_contract.py](../src/mango/design_contract.py) and [circuit.py](../src/mango/circuit.py) | `test_workflow`, `test_motion`, `test_rotary_holdout` |
| Read sessions, preserve legacy files, lock a project and replace individual files | [project_store.py](../src/mango/project_store.py) | `test_integrity` |
| Save a complete design across several files and resume an interrupted save | [publication.py](../src/mango/publication.py) | `test_integrity`, `test_inspection_cart` |
| Run the build helper and check a candidate against the saved files | [runner.py](../src/mango/runner.py) | `test_runner`, `test_rebuild` |
| Connect a Studio command to a request and recover a completed job | [jobs.py](../src/mango/jobs.py), [design_jobs.py](../src/mango/design_jobs.py) and [doodle_jobs.py](../src/mango/doodle_jobs.py) | `test_jobs`, `test_design_jobs`, `test_doodle_jobs`, `test_studio_jobs` |
| Submit a build, follow progress and reconnect | [jobs.js](../src/mango/web/jobs.js), [composer.js](../src/mango/web/composer.js) and [studio.js](../src/mango/web/studio.js) | `jobs.test.mjs`, `test_studio_jobs` |
| Load a version and present its result, history and evidence | [review.js](../src/mango/web/review.js), [review-views.js](../src/mango/web/review-views.js) and [studio.js](../src/mango/web/studio.js) | `review.test.mjs`, `review-views.test.mjs`, `test_web_studio` |
| Select parts, control visibility and restore navigation | [inspection.js](../src/mango/web/inspection.js), [part-views.js](../src/mango/web/part-views.js) and [panels.js](../src/mango/web/panels.js) | `inspection.test.mjs` |
| Seek, play and switch between recorded traces | [playback.js](../src/mango/web/playback.js) and [motion.js](../src/mango/web/motion.js) | `playback.test.mjs`, `motion.test.mjs`, `test_motor_playback` |
| Display motion, explain a failure and propose a correction | [playback-view.js](../src/mango/web/playback-view.js) and [diagnosis.js](../src/mango/web/diagnosis.js) | `renderer.test.mjs`, `test_web_studio` |
| Propose, apply and undo a part change | [component-changes.js](../src/mango/web/component-changes.js) and [drive.js](../src/mango/web/drive.js) | `component-changes.test.mjs`, `drive.test.mjs`, `test_board_change`, `test_change_parity` |
| Align two versions and render their geometry | [comparison.js](../src/mango/web/comparison.js), [viewport.js](../src/mango/web/viewport.js) and [raster.js](../.agents/skills/mango/scripts/raster.js) | `component-changes.test.mjs`, `renderer.test.mjs`, `test_offline` |
| Simulate motor loads, feedback faults and controller signals | [dynamics.py](../src/mango/dynamics.py), [plant.py](../src/mango/plant.py) and [replay_io.py](../src/mango/replay_io.py) | `test_plant`, `test_control`, `test_firmware` |
| Generate controller evidence and check it on review or export | [verification.py](../src/mango/verification.py), [evidence.py](../src/mango/evidence.py) and [archive_replay.py](../src/mango/archive_replay.py) | `test_verification`, `test_verification_history`, `test_replay_diff` |

Use the owning module for new code. Existing imports such as `workflow.session` and `workflow.criteria` still work. Keep project storage independent of the workflow, provider processes and UI.

## Follow a request

The CLI calls `workflow.resume`, which takes the project lock. Studio’s job service already owns that lock and calls `resume_locked`. Both paths use the same repair budget and build checks. Approval follows the same locking convention.

| Saved phase | What happens next | Recovery rule |
| --- | --- | --- |
| `design` | Ask for a design or repair. A reply spends one attempt. | A cancelled call preserves the remaining allowance. A rejected reply uses one attempt. |
| `publish` | Apply the saved response and record the generated files Mango owns. | Skip matching files. Stop on a conflicting edit. Resume without asking for a new reply. |
| `build` | Run local CAD and verification on the published files. | A failed build can return to `design` with the diagnostic and remaining attempts. |
| `done` | Show the current result. | A repeated resume of a reviewed or approved candidate only reads its status. |

Doodle uses a separate `demo` phase with bundled inputs. A supported board change on a generated robot starts at `publish` with a prepared response and no provider allowance.

Three details matter when changing this code.

1. **Freeze the plan before checking geometry.** An invalid shape can be useful context for a repair. The repaired design must still meet the original limits. Keep the rejected geometry in memory and out of project files.
2. **Save the response before replacing files.** Each file replacement is atomic. The complete set can be interrupted. Check all intended changes against the recorded digests first and check each pending file again immediately before writing.
3. **Keep prompts out of control flow.** A backend may implement `format_request(*, intent, previous, issue, components)` to prepare its own input for `generate`. The default formatter renders the text contract. The [local benchmark](../tools/local_holdout.py) consumes the diagnostic directly.

## Review a version in Studio

Start in `studio.js` for workspace startup, run changes and coordination between screens. Keep view state in the modules below. The current browser entry point reaches 20 modules, including the lazy-loaded prompt editor. Their imports are acyclic. When adding a module, register it in `STATIC` in [studio.py](../src/mango/studio.py) and in the wheel checks. Offline review embeds its own copy of the shared renderer, so test a newly generated offline page after changing it.

`createJobs` manages one progress stream per workspace. Doodle and the prompt editor supply the UI callbacks. A retry after a lost submission reuses the exact request body. Once the server accepts a command, reconnect through `jobs/session`. Read the job snapshot and subscribe after its sequence number. Stop and resume can reuse a job ID, so callbacks that await a read must check `active()` before changing the screen. On completion, interruption or failure, the controller closes the stream and checks that the session still points to this job.

`createReview` publishes a summary and its geometry together. A failure before CAD opens with the recorded diagnosis alone. When reads overlap, only the latest request can change the review or display an error. Compare the captured summary object with `review.info` after asynchronous work. A run with the same number can be reopened while a request is pending.

Studio creates review and part views together after a version opens or its summary changes. Each captures the same run, model and candidate. Both entry points use the same evidence renderer. Keep check grouping and history ordering in `review-views.js`. Render project text with [elements.js](../src/mango/web/elements.js). A check with a missing requirement belongs under Other checks.

`createInspection` owns selection, part visibility and toolbar controls. Selecting another isolated part keeps the original camera for Show all. Refreshing the same assembly preserves the selection. Switching runs clears it. The viewport owns the meshes and camera.

`createPanels` owns the navigation stack, expanded sections, scroll position and keyboard focus. Playback suspends the panel and receives a function that restores it. Restore expanded sections before focusing a nested check. Switching runs discards the restore function.

`createPlayback` owns the selected trace, elapsed time and animation frame. Switching between ideal and motor traces keeps the time within the new duration. Selecting a diagnosis pauses at its recorded instant, which can fall between samples. `motion.js` computes poses and paths.

`createPlaybackView` reads the saved trace for the open review. Discard a late response if the user closes the panel, opens a different review or starts another read. Only move meshes when the preview has an origin and placement agrees with the recording. Older previews can still show paths. On exit, stop the animation, restore part visibility and camera, then restore focus. Use `diagnosis.js` for both the text beside the timeline and the editable correction.

## Change a component

The part picker and prompt editor use the same catalog matching rules. A match opens a proposal. Only the confirmation submits a change against the displayed candidate. The server rechecks the proposal and original requirements before rebuilding. Keep the job token, retry logic and progress stream in the workspace and `createJobs`.

| Workspace | State owner | Recovery |
| --- | --- | --- |
| Doodle Drive | `createDriveChanges` owns the catalog, pending change and most recent result. | Keep the base run visible through Stop and Resume. Check the run, candidate and part numbers before comparing. If a rebuild failed before creating a run, use the server's saved Undo candidate. |
| Prompt design | `createBoardChanges` owns the driver slots and reversible job. | Resolve a request against the focused slot or ask which driver to change. Recheck the slot and candidate at confirmation. Clear a draft only when the accepted change answers it. Undo preserves the draft. |

`createComparison` aligns the same part ID in both runs. Use STEP bounds when both runs have them. Otherwise label both measurements as mesh estimates. Fit the pair once so toggling Before and After preserves scale and orientation. Closing the dialog invalidates pending reads and releases the meshes.

## Check Studio locally

Check these transitions locally before changing how Studio opens a result.

1. Stop a build, resume it and reload during the build. The same job should reach review once. Reopen a failed design and check that a correction still targets the failing part.
2. Open Review and play motion. Focus the timeline, press Page Up to visit the next mark, then Shift+Right to advance one sample. Escape should return focus to Play motion.
3. Open History and switch versions. The selected row, title and model should agree. In Explore parts, select a part and press Escape. Focus should return to its row.
4. Isolate a part, return to the list and select a hidden part. Only the new selection should be visible. Show all should restore the original camera.
5. On a failed run, open a part's Technical details, choose a motion check and show its first failure. Press Escape twice. The check should have focus in the expanded section, with the inspection toolbar visible.
6. On Doodle Drive, swap a driver, reload and compare both versions. Toggle the part, close and reopen the dialog, then undo. Check the original part number and wiring on the restored run.
7. On a generated cart, request a smaller driver. Confirm the proposed change, type a different edit, reload and undo. The edit should still be there. A request with additional constraints must retain those constraints.

### Rendering performance

The viewport owns a buffer for identifying the part under the pointer. Playback, the comparison dialog and offline review skip that buffer. Interactive frames clear old part IDs before reuse. The shared renderer reuses color, depth and projected vertex storage while moving. The viewport drops this storage on the idle redraw or when a new model loads.

The local review compared `7b3107e` with the refactor on the same Mac. Each timing is the median of three runs. The small assembly played at the same cadence with less allocation. The larger assembly used about 48% less time per median draw.

| Measurement | Before | After |
| --- | ---: | ---: |
| Chrome, Doodle with 17,899 faces, median / p95 draw | 7.7 / 8.6 ms | 7.7 / 8.6 ms |
| Median time between moving frames | 33.3 ms | 33.4 ms |
| Canvas width and height writes across 72 moving frames | 144 | 2 |
| Cumulative new part ID buffers over those frames | 167.3 MiB | 0 MiB |
| Node, Doodle Power with 288,143 faces, median / p95 draw | 39.17 / 56.01 ms | 20.35 / 28.21 ms |

For the browser check, open the same run in Chrome at 1280 × 800. Focus the timeline, press Home and start playback. Time calls to `window.raster` on the main canvas. The moving canvas was 1024 × 595. Skip the first ten frames and time the next sixty. Count canvas size writes and sum the byte lengths of newly allocated part ID arrays across all 72 frames. Peak memory was outside the scope of this measurement. In a separate paused run, canvas pixels matched at Home, Page Up, Shift+Right, Page Up and End.

For an isolated CPU comparison, run the [local profiler](../tools/profile_studio.mjs) on the **same preview file** in each checkout. For older revisions, copy the profiler into their `tools/` directory first.

```sh
node tools/profile_studio.mjs /path/to/project/runs/002/preview.html
```

The profiler reads embedded model JSON and runs the checkout's renderer. It hashes every image and part ID buffer across 30 camera positions with poses, selection and section cuts. It excludes six warmup frames from timing. Compare the hashes first. They matched in all six runs. This measures CPU drawing only. Browser scheduling, overlays and display costs need a browser trace. Profile a dense assembly in the browser before changing the playback clock or resolution.

## Reproduce a controller study

The [ideal replay](../src/mango/control_replay.py) and the motor simulation share encoder fault handling and trace formatting. The motor simulation integrates mass, friction and wheel motion. Each case carries its own inertia and drag so direct replay, the half-step check and firmware testing use the same load. Firmware testing feeds the simulated readings into the compiled controller.

`verification.stage` writes evidence before the outer manifest is sealed. Project and archive readers check file bytes against that manifest, then use `evidence.check_records` to validate the input identity, traces, motor model, firmware records and verdicts. Each motor case needs both a controller trace and a world trace. Checking an existing record requires no compiler. Explicit archive replay recomputes the simulation and compares its outputs with the saved records.

## Check a change locally

```sh
uv run --frozen python tools/parallel_tests.py -j 2 test_integrity test_workflow test_design_jobs
node --test tests/*.test.mjs
uv run --frozen python tools/parallel_tests.py -j 2 test_studio_jobs test_web_studio test_motor_playback test_smoke
uv run --frozen python tools/parallel_tests.py -j 2 test_plant test_verification test_verification_history
```

For save or recovery changes, start with `test_integrity.InterruptionTests`. It interrupts a request before and after each write, resumes it and checks the inputs seen by every build. For new runtime modules, update `WHEEL_REQUIRED` in [smoke.py](../tools/smoke.py) and test an installed wheel using the [contributor instructions](GUIDE.md#contribute).
