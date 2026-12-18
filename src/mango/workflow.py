"""Orchestrate a design without giving a provider write access to the project.

A request moves through phases recorded in .mango.json:

    design   ask the provider (counts one of ATTEMPTS when a reply arrives)
    publish  the validated reply is saved in the session; write it into the project files
    build    the files are saved; build and verify them locally
    done     nothing pending

Every step is safe to repeat after an interruption. Only one process changes a project at a time.
"""

import os
import shutil
from dataclasses import dataclass
from uuid import uuid4

from . import DOODLE, circuit, design_contract, geometry, providers, runner
from .design_contract import CONTRACT, criteria, instructions, parse, records, redact, scrub
from .project_store import (
    ATTEMPTS, COMPILER, DESIGN_PHASES, LEGACY_COMPILERS, PENDING, SAVED, SESSION_FORMAT, STATE, TEMP,
    clean, compiler_digest, compilers, design, editable, file_digest, intent_file, locks, pending,
    projects, read_object, require_lock, reserve, retain, schema, session, text_digest, upgrade, write, write_session,
)
from .publication import digests, publish, targets

# Keep the original workflow import surface for callers with existing projects.
__all__ = [
    "approve", "approve_locked", "begin", "build", "demo", "design_request", "discard",
    "finish_run", "prepare_revision", "provider_name", "resume", "resume_locked",
    "ATTEMPTS", "COMPILER", "CONTRACT", "LEGACY_COMPILERS", "SAVED", "SESSION_FORMAT", "STATE", "TEMP",
    "clean", "compiler_digest", "compilers", "criteria", "design", "digests", "editable", "file_digest",
    "instructions", "intent_file", "locks", "parse", "projects", "publish", "records", "redact",
    "reserve", "retain", "schema", "scrub", "session", "targets", "text_digest", "upgrade", "write",
    "write_session",
]


def provider_name(preferred=None, backend=providers):
    available = backend.installed()
    selected = preferred or os.getenv("MANGO_PROVIDER") or next(iter(available), None)
    if selected not in available:
        reason = f"Cannot find {selected}" if selected else "No provider found"
        raise providers.ProviderError(
            f"{reason} on PATH. Run mango providers or try mango demo.",
            code="missing",
            provider=selected or "",
        )
    return selected


# ---- Requests ------------------------------------------------------------------------------


def design_request(prompt, provider=None, model=None, *, backend=providers):
    """Prepare a request without allocating a project or starting a provider."""
    if not prompt.strip():
        raise ValueError("Describe what the robot should do.")
    provider = provider_name(provider, backend)
    request = prompt.strip()
    return {
        "kind": "design",
        "request": request,
        "intent": request,
        "provider": provider,
        "model": model,
        "phase": "design",
        "issue": "",
        "attempts_left": ATTEMPTS,
        "criteria": None,
    }


def prepare_revision(revise, state, *, part=None):
    """Caller holds the lock. Return a seed only when a new project is needed."""
    request = state["request"]
    current = session(revise)
    previous = design(revise)
    if not previous:
        raise ValueError("No design to revise. Resume the unfinished project instead.")
    if current.get("phase") == "publish":
        raise ValueError("A design save was interrupted. Run mango resume to finish it first.")
    turn = "Revision: " + request
    if part:
        turn = (
            f"Revision for part {part['id']} ({part['name']}): {request}"
            "\nRetain stable IDs and preserve unrelated parts. Adjust mating parts only as needed."
        )
        state["focus"] = part["id"]
    state.update(kind="revision", intent=intent_file(revise).rstrip() + "\n\n" + turn)
    if editable(revise, current):
        if current.get("phase") == "build" or (current.get("phase") == "design" and current["attempts_left"]):
            raise ValueError("An edit is unfinished. Run mango resume or mango discard before revising.")
        if current.get("circuit_files"):
            state["circuit_files"] = current["circuit_files"]
        if current.get("compiler"):
            state["compiler"] = current["compiler"]
        return None
    return previous


def begin(prompt, provider=None, model=None, destination=None, revise=None, *, backend=providers):
    state = design_request(prompt, provider, model, backend=backend)
    if revise is not None:
        with locks.hold(revise):
            previous = prepare_revision(revise, state)
            if previous is None:
                _save_request(revise, state, session(revise))
                return revise
        # Keep custom Python projects intact. Seed a new design from their brief and plan.
        state["seed"] = previous
        project = reserve(revise.name + " revision", destination)
    else:
        project = reserve(prompt, destination)
    _save_request(project, state, {})
    return project


def conversation(state):
    """Older CLI projects saved just the most recent request."""
    if "turns" in state:
        return state["turns"]
    return [state["request"]] if state.get("request") else []


def _save_request(project, state, previous):
    state.update(turns=[*conversation(previous), state["request"]],
                 replies=previous.get("replies", {}), inputs=digests(project))
    write_session(project, state)


def demo(destination=None, cad_dir=None, *, power=False, motor=None, board="2130"):
    from . import drive, reference_drive

    if motor is not None and (not cad_dir or motor not in drive.motor_numbers()):
        raise ValueError("Choose a supported drive motor and supply --cad-dir")
    if power and not cad_dir:
        raise ValueError("The power study requires a vendor CAD directory")
    if board != "2130" and not cad_dir:
        raise ValueError("Use --cad-dir for a driver selection")
    models = reference_drive.load_models(cad_dir, power=power, board=board) if cad_dir else None
    name = "doodle-power" if power else "doodle-drive" if models else "doodle"
    project = reserve(name, destination)
    for name in ("intent.txt", "plan.json", "model.py", "guide.md", "components.json"):
        shutil.copyfile(DOODLE / name, project / name)
    shutil.copytree(DOODLE / "extras", project / "extras", ignore=shutil.ignore_patterns("__pycache__"))
    state = {"kind": "demo", "request": "Build the Doodle demo", "phase": "demo"}
    if models:
        state.update(motor=motor or "5133", power=power, driver=board, drive_version=reference_drive.INPUT_VERSION)
        reference_drive.configure(project, models, state["motor"], board)
    write_session(project, state)
    return project


async def resume(project, emit=print, provider=None, model=None, *, observe=None, backend=providers):
    with locks.hold(project):
        clean(project)
        state = session(project)
        attempt = state.get("attempt")
        drive = None
        if attempt and state.get("kind") == "demo" and state.get("change"):
            from .doodle_jobs import Doodle

            drive = Doodle()
            if drive.recover(project, attempt):
                return runner.snapshot(project)
        elif attempt and state.get("phase") in PENDING:
            if result := recover_run(project, state, attempt):
                return result
            if state["phase"] in {"design", "build"} and state.get("inputs") != digests(project):
                raise ValueError("Project changed since the request was saved.")
        result = await resume_locked(project, emit, provider, model, attempt=attempt, observe=observe, backend=backend)
        if drive:
            drive.settle(project, attempt, result.run.name)
        return result


def recover_run(project, state, attempt):
    """Close the gap between a published run and its conversation save, once."""
    require_lock(project)
    if not attempt or state.get("attempt") != attempt:
        return None
    result = runner.snapshot(project)
    if not result.candidate or read_object(result.run / "report.json").get("attempt") != attempt:
        return None
    if state.get("phase") in PENDING:
        finish_run(project, state, result)
        result.pending = ""
    return result


async def _resume_demo(project, state, emit, stage, attempt):
    if state.get("replacing"):
        from . import reference_drive

        reference_drive.apply_change(project, state)
        state.pop("replacing")
        state.pop("previous_driver", None)
        write_session(project, state)
    if (project / "model.py").read_bytes() != (DOODLE / "model.py").read_bytes():
        raise ValueError("Demo model changed. Inspect it before running mango build.")
    stage("cad")
    result = await runner.run(project, emit=emit, locked=True, attempt=attempt)
    state.update(phase="done")
    write_session(project, state)
    return result


@dataclass
class _Draft:
    """The last reply can have invalid geometry. Compare edits against the files on disk."""

    source: dict
    original: str
    managed: dict | None
    previous: dict

    @classmethod
    def load(cls, project, state, source):
        managed = circuit.read(project, state.get("circuit_files"))
        previous = state.get("seed") or source
        if managed:
            previous = {**previous, "circuit": managed}
        repairing = state.get("issue") or state["phase"] == "build"
        if repairing and state.get("criteria") is None and previous.get("plan"):
            state["criteria"] = criteria(previous["plan"])  # Implicitly frozen by 0.1.0 sessions
        return cls(source, intent_file(project), managed, previous)

    def check_unchanged(self, project, state, before, expected):
        if (
            not editable(project, state)
            or digests(project) != before
            or design(project) != self.source
            or intent_file(project) != self.original
            or session(project) != expected
        ):
            raise ValueError("Project changed while designing. Your edits have been preserved.")


def _retry(project, state, issue, emit):
    """Both kinds of failure spend the same budget, including across restarts."""
    state.update(phase="design", issue=issue)
    write_session(project, state)
    if state["attempts_left"]:
        emit(f"Repair {ATTEMPTS - state['attempts_left']}/{ATTEMPTS - 1}  ·  {issue[:240]}")


async def _design_once(project, state, draft, *, backend, emit, stage, notify):
    issue = state.get("issue", "")
    if state["attempts_left"] <= 0:
        raise RuntimeError(
            f"Stopped after two repair attempts. {issue}\n"
            "Edit the design and run mango build, or ask for a change with mango revise."
        )
    selected = provider_name(state["provider"], backend)
    write_session(project, state)
    expected = session(project)
    stage("repair" if issue else "requirements")
    label = "Repairing the design" if issue else "Planning the robot"
    emit(f"{label}  ·  {backend.PROVIDERS[selected]}")
    before = digests(project)
    prompt = design_contract.request(backend, project, state["intent"], draft.previous, issue, draft.managed)
    notify("call")
    text = await backend.generate(selected, prompt, model=state["model"])
    state["attempts_left"] -= 1  # A failed or cancelled call never consumes a reply.
    emit("Checking the plan and feature dimensions")
    try:
        payload, frozen = design_contract.accept(text, draft.managed, before, state)
        # A geometry error may be repaired, but only against this plan's original limits.
        draft.previous = payload
        state["criteria"] = frozen
        plan = payload["plan"]
        geometry.validate(payload["geometry"], plan["parameters"], {p["id"] for p in plan["parts"]})
    except (ValueError, KeyError, TypeError, OverflowError) as exc:
        notify("invalid_plan")
        _retry(project, state, f"Invalid design. {exc}", emit)
        return
    draft.check_unchanged(project, state, before, expected)
    # CLI builds need the same crash recovery as jobs started in Studio.
    state.setdefault("attempt", uuid4().hex)
    state.update(phase="publish", response=payload, before=before)
    write_session(project, state)  # From here the reply survives any interruption.
    publish(project, state)
    draft.source = design(project)
    draft.managed = payload.get("circuit")
    draft.original = intent_file(project)


async def resume_locked(
    project, emit, provider=None, model=None, *, attempt=None, stage=lambda _: None, observe=None, backend=providers
):
    """Advance the saved phase under the caller's writer lock. Studio already holds it."""
    require_lock(project)
    notify = observe if observe is not None else lambda event: None
    state = session(project)
    source = design(project)  # Refuse newer plan or geometry formats before any write.
    phase = state.get("phase")
    if phase in (None, "done"):
        current = runner.snapshot(project)
        if current.status in {"review", "approved"}:
            return await runner.run(project, "status", emit=emit)
        raise RuntimeError("Use build for local edits or revise to request a change.")
    if phase == "demo":
        return await _resume_demo(project, state, emit, stage, attempt)
    needed = {"provider", "model", "intent", "attempts_left"}
    if phase not in DESIGN_PHASES or not needed <= state.keys():
        raise ValueError("Invalid Mango session. Check .mango.json.")
    if phase == "publish":
        emit("Finishing the design save that was interrupted")
        publish(project, state)
        source = design(project)
    if not editable(project, state):
        raise ValueError("The model has local changes. Build it directly or request a revision.")
    if provider and provider != state["provider"]:
        state.update(provider=provider, model=model)
    if model:
        state["model"] = model

    draft = _Draft.load(project, state, source)
    while True:
        if state["phase"] == "design":
            await _design_once(project, state, draft, backend=backend, emit=emit, stage=stage, notify=notify)
            continue
        try:
            stage("cad")
            notify("build")
            result = await runner.run(
                project, emit=emit, locked=True, attempt=attempt or state.get("attempt"), recipe_only=bool(attempt)
            )
        except RuntimeError as exc:
            notify("build_failed")
            _retry(project, state, redact(str(exc), project)[-3500:], emit)
            continue
        finish_run(project, state, result)
        return result


def finish_run(project, state, result):
    """Record the same conversation entry after a build or recovery of its published run."""
    if state.get("turns"):
        reply = {"run": result.run.name, "name": result.name}
        if state.get("focus"):
            reply["part"] = state["focus"]
        if state.get("corrects"):
            reply["corrects"] = state["corrects"]  # The failed run it answers stays reviewable
        state["replies"][str(len(state["turns"]))] = reply
    state.update(phase="done", issue="")
    write_session(project, state)
    _prune(project, state)


def _prune(project, state):
    """Haito fork: with MANGO_KEEP_RUNS=N, keep the newest run, N reviewed runs and approved releases."""
    keep = os.getenv("MANGO_KEEP_RUNS", "")
    if not (keep.isdecimal() and int(keep) >= 1):
        return
    from .runner import prune_runs

    replies = [r for r in state.get("replies", {}).values() if isinstance(r, dict)]
    named = {r.get("run") for r in replies} | {r.get("corrects") for r in replies}
    prune_runs(project, int(keep), {str(n).zfill(3) for n in named if n})


# ---- Local actions -------------------------------------------------------------------------


async def build(project, emit=print):
    """Rebuild the project's current files without a model call."""
    with locks.hold(project):
        clean(project)
        if session(project).get("phase") == "publish":
            raise ValueError("A design save was interrupted. Run mango resume to finish it first.")
        design(project)  # Refuse plan or geometry formats newer than this Mango before writing
        result = await runner.run(project, emit=emit, locked=True)
        _prune(project, session(project))
        return result


async def approve(project, candidate, emit=print):
    """Archive a reviewed candidate, never while a requested change is still unfinished."""
    with locks.hold(project):
        return await approve_locked(project, candidate, emit)


async def approve_locked(project, candidate, emit):
    """Share the terminal approval path with callers already holding the writer lock."""
    require_lock(project)
    session(project)  # Refuse formats newer than this Mango
    design(project)
    request = pending(project)
    if request:
        raise ValueError(
            f"A requested change is unfinished: {request!r}. The candidate predates it. "
            "Finish it with mango resume, or keep the current design with mango discard."
        )
    return await runner.run(project, "approve", candidate, emit, locked=True)


def discard(project):
    """Drop an unfinished request. Project files and earlier runs stay as they are."""
    with locks.hold(project):
        state = session(project)
        if state.get("phase") not in PENDING:
            raise ValueError("Nothing to discard. This project has no unfinished request.")
        if state["phase"] == "publish":
            raise ValueError("A design save was interrupted. Run mango resume to finish it first.")
        request = pending(project)
        for key in ("response", "before", "seed", "measurements"):
            state.pop(key, None)
        state.update(phase="done", issue="", discarded=request)
        write_session(project, state)
        return request
