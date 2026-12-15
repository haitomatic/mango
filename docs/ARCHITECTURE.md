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

## Check a change locally

```sh
uv run --frozen python tools/parallel_tests.py -j 2 test_integrity test_workflow test_design_jobs
```

For save or recovery changes, start with `test_integrity.InterruptionTests`. It interrupts a request before and after each write, resumes it and checks the inputs seen by every build. For new runtime modules, update `WHEEL_REQUIRED` in [smoke.py](../tools/smoke.py) and test an installed wheel using the [contributor instructions](GUIDE.md#contribute).
