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
| Play a saved trace and inspect a failure | [playback.js](../src/mango/web/playback.js) and [motion.js](../src/mango/web/motion.js) | `playback.test.mjs`, `motion.test.mjs`, `test_motor_playback` |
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

`createJobs` manages one progress stream per workspace. Doodle and the prompt editor supply the UI callbacks. A retry after a lost submission reuses the exact request body. Once the server accepts a command, reconnect through `jobs/session`. Read the job snapshot and subscribe after its sequence number. Stop and resume can reuse a job ID, so callbacks that await a read must check `active()` before changing the screen. On completion, interruption or failure, the controller closes the stream and checks that the session still points to this job.

`createReview` publishes a summary and its geometry together. A failure before CAD opens with the recorded diagnosis alone. When reads overlap, only the latest request can change the review or display an error. Compare the captured summary object with `review.info` after asynchronous work. A run with the same number can be reopened while a request is pending.

Studio creates review and part views together after a version opens or its summary changes. Each captures the same run, model and candidate. Both entry points use the same evidence renderer. Keep check grouping and history ordering in `review-views.js`. Render project text with [elements.js](../src/mango/web/elements.js). A check with a missing requirement belongs under Other checks.

`createInspection` owns selection, part visibility and toolbar controls. Selecting another isolated part keeps the original camera for Show all. Refreshing the same assembly preserves the selection. Switching runs clears it. The viewport owns the meshes and camera.

`createPanels` owns the navigation stack, expanded sections, scroll position and keyboard focus. Playback suspends the panel and receives a function that restores it. Restore expanded sections before focusing a nested check. Switching runs discards the restore function.

`createPlayback` owns the selected trace, elapsed time and animation frame. Switching between ideal and motor traces keeps the time within the new duration. Selecting a diagnosis pauses at its recorded instant, which can fall between samples. `motion.js` computes poses and paths. Studio draws them and restores the camera on exit.

Check these transitions locally before changing how Studio opens a result.

1. Stop a build, resume it and reload during the build. The same job should reach review once. Reopen a failed design and check that a correction still targets the failing part.
2. Open Review and play motion. Focus the timeline, press Page Up to visit the next mark, then Shift+Right to advance one sample. Escape should return focus to Play motion.
3. Open History and switch versions. The selected row, title and model should agree. In Explore parts, select a part and press Escape. Focus should return to its row.
4. Isolate a part, return to the list and select a hidden part. Only the new selection should be visible. Show all should restore the original camera.
5. On a failed run, open a part's Technical details, choose a motion check and show its first failure. Press Escape twice. The check should have focus in the expanded section, with the inspection toolbar visible.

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
