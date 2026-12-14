"""Run the bundled CAD helper and browse its snapshots without loading project code."""

import asyncio
import hashlib
import json
import os
import sys
from collections import deque
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from . import SKILL, skill_module
from .providers import stop_process

locks = skill_module("lock")
schema = skill_module("plan")
decision = skill_module("decision")
STATE = ".mango.json"
PENDING = {"design", "publish", "build", "demo"}
STUDIES = ("balance", "costs", "energy")
ATTEMPT = "attempt.json"  # A failed run's file hashes. Never a candidate, never approvable.


class DesignChanged(ValueError):
    """The editable files no longer match the latest run's snapshot."""


class EvidenceChanged(ValueError):
    """A recorded file no longer matches what the run recorded."""

    def __init__(self, message, names):
        super().__init__(message)
        self.names = names


@dataclass
class Snapshot:
    project: Path
    run: Path | None
    name: str
    status: str = "draft"
    candidate: str | None = None
    checks: list[dict] = field(default_factory=list)
    error: str = ""
    archive: Path | None = None
    pending: str = ""  # A requested change that has no reviewed candidate yet
    freshness: str = "current"  # "changed" when the design files moved on after the run
    missing: list[str] = field(default_factory=list)  # Recorded files that no longer match


def _files(path: Path):
    if path.is_symlink():
        raise ValueError(f"Unexpected symlink at {path}")
    if path.is_dir():
        for child in path.iterdir():
            if child.name not in (".DS_Store", "__pycache__"):
                yield from _files(child)
    elif path.is_file():
        yield path
    else:
        raise ValueError(f"Expected a regular file at {path}")


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_evidence(run: Path, hashes: dict) -> dict | None:
    """Check the recorded verification subtree without trusting manifest paths."""
    folder = run / "verification"
    expected = {k: v for k, v in hashes.items() if k.startswith("verification/")}
    if not expected and not folder.exists() and not folder.is_symlink():
        return  # Earlier candidates and designs without a controller.
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("Missing or invalid controller evidence")
    actual = {p.relative_to(run).as_posix(): _digest(p) for p in _files(folder)}
    if not expected or actual != expected:
        raise ValueError("Controller evidence changed. Rebuild before replay.")
    from .verification import INPUTS, check_binding

    inputs = {name: hashes[name] for name in INPUTS if name in hashes}
    index = check_binding(run, hashes)
    for name, digest in inputs.items():
        path = run / name
        if (any((run / parent).is_symlink() for parent in path.relative_to(run).parents)
                or path.is_symlink() or not path.is_file() or _digest(path) != digest):
            raise ValueError(f"Controller input changed: {name}")
    return index


def _candidate(project: Path, latest: Path) -> str:
    # Match the skill's manifest format so browsing needs no subprocess. The
    # helper independently verifies this ID and every file again on approval.
    manifest = latest / "manifest.json"
    artifacts = {p.relative_to(latest).as_posix(): _digest(p) for p in _files(latest) if p != manifest}
    listing = manifest.read_bytes()
    recorded = json.loads(listing)
    if artifacts != recorded:
        names = sorted(k for k in artifacts.keys() | recorded.keys() if artifacts.get(k) != recorded.get(k))
        raise EvidenceChanged("Candidate contents changed. Rebuild before approval.", names)
    if any(key.startswith("verification/") for key in recorded):
        from .verification import review

        review(latest, recorded)
    inputs = ["intent.txt", "plan.json", "model.py", "guide.md"]
    for optional in ("components.json", "extras"):
        if (project / optional).exists() or (project / optional).is_symlink():
            inputs.append(optional)
    try:
        source = {
            f"source/{p.relative_to(project).as_posix()}": _digest(p)
            for name in inputs
            for p in _files(project / name)
        }
    except ValueError as exc:
        # A removed or linked design file is a design change, not a change to the run.
        raise DesignChanged(f"{exc}. Rebuild before approval.") from exc
    if source != {k: v for k, v in artifacts.items() if k.startswith("source/")}:
        raise DesignChanged("Design changed. Rebuild before approval.")
    return f"{latest.name}-{hashlib.sha256(listing).hexdigest()[:12]}"


def _read(path: Path) -> dict:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing or invalid {path.name}")
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict):
        raise TypeError(f"Invalid {path.name}")
    return data


def attempt_files(data: bytes, run: str) -> dict[str, str]:
    """The file hashes a failed run's attempt record lists. ValueError when it is not one."""
    record = json.loads(data)
    files = record.get("files") if isinstance(record, dict) else None
    if (
        not isinstance(files, dict)
        or record.get("format_version") != 1
        or record.get("run") != run
        or record.get("status") != "failed"
        or ATTEMPT in files
        or not all(isinstance(k, str) and isinstance(v, str) and len(v) == 64 for k, v in files.items())
    ):
        raise ValueError(f"Run {run} has an unsupported attempt record")
    return files


def attempt_id(run: Path) -> str | None:
    """Name a failed run's recorded evidence like a candidate: run number and record digest."""
    record = run / ATTEMPT
    if record.is_symlink() or not record.is_file():
        return None
    data = record.read_bytes()
    attempt_files(data, run.name)
    return f"{run.name}-{hashlib.sha256(data).hexdigest()[:12]}"


def recorded_failure(project: Path, attempt: str, check: str) -> dict:
    """One failed check of the project's newest run, read through that run's attempt record.

    The run must be the newest, its record must still have this attempt ID and each file read must
    match the record. Returns the run, the job that built it, the check's evidence row as the shared
    summary shows it, and the first failure its replay recorded, if any. ValueError otherwise.
    """
    rows = history(project)
    if not rows or rows[0]["attempt"] != attempt:
        raise ValueError("Only the newest failed run, unchanged, can be corrected")
    run = project / "runs" / rows[0]["run"]

    def load(name):
        path = run / name
        if any(p.is_symlink() for p in (run, path.parent, path)) or not path.is_file():
            raise ValueError(f"{name} is missing")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != files[name]:
            raise ValueError(f"{name} differs from the attempt record")
        return json.loads(data)

    record = (run / ATTEMPT).read_bytes()
    if f"{run.name}-{hashlib.sha256(record).hexdigest()[:12]}" != attempt:
        raise ValueError("The failed run changed")
    files = attempt_files(record, run.name)
    report = load("report.json")
    plan = load("source/plan.json") if "source/plan.json" in files else {}
    studies = {"simulation": load("simulation.json")} if "simulation.json" in files else {}
    rows = decision.evidence_rows(report.get("checks") or [], plan, studies)
    row = next((r for r in rows if r["id"] == check and r["status"] == "fail"), None)
    if report.get("status") != "failed" or row is None:
        raise ValueError("That check did not fail in this run")
    failure = None
    if row["at_s"] is not None:
        failure = studies["simulation"]["metrics"][check].get("failure")
    return {"run": run.name, "job": report.get("attempt"), "row": row, "failure": failure}


def pending(project: Path) -> str:
    """Describe the change a session is still working on. Read as data, never executed."""
    with suppress(OSError, ValueError, TypeError):
        state = _read(project / STATE)
        if state.get("phase") in PENDING:
            request = state.get("request") or str(state.get("intent", "")).rsplit("Revision: ", 1)[-1]
            return " ".join(str(request).split())[:200] or "Design request"
    return ""


def history(project: Path) -> list[dict]:
    """Every run, newest first, with the status and ID it recorded. Only the latest is rechecked.

    A failed run that recorded its evidence carries an attempt ID instead of a candidate.
    """
    runs = project / "runs"
    if runs.is_symlink() or not runs.is_dir():
        return []
    rows = []
    numbered = [p for p in runs.iterdir() if p.name.isdecimal() and p.is_dir() and not p.is_symlink()]
    for path in sorted(numbered, key=lambda p: int(p.name), reverse=True):
        row = {"run": path.name, "status": "incomplete", "candidate": None, "attempt": None, "archive": None}
        with suppress(OSError, ValueError, TypeError):
            row["status"] = str(_read(path / "report.json").get("status", "incomplete"))
        manifest = path / "manifest.json"
        if row["status"] == "review" and manifest.is_file() and not manifest.is_symlink():
            row["candidate"] = f"{path.name}-{_digest(manifest)[:12]}"
        elif row["status"] == "failed":
            with suppress(OSError, ValueError, TypeError):
                row["attempt"] = attempt_id(path)
        archive = project / "releases" / f"v{path.name}.zip"
        if archive.is_file() and not archive.is_symlink():
            row["archive"] = archive
        rows.append(row)
    return rows


def approved_archive(project: Path, number: str, candidate: str) -> Path | None:
    """Read the local receipt. An invalid archive must never grant approval."""
    archive = project / "releases" / f"v{number}.zip"
    if archive.parent.is_symlink() or archive.is_symlink():
        raise ValueError("Use a local releases folder")
    if archive.exists():
        with ZipFile(archive) as z:
            receipt = json.loads(z.read("approval.json"))
        if not isinstance(receipt, dict) or receipt.get("candidate") != candidate:
            raise EvidenceChanged(
                "Release belongs to a different candidate. Rebuild.", [f"releases/{archive.name}"]
            )
        from .verification import check_receipt

        index = project / "runs" / number / "verification/index.json"
        if index.parent.is_symlink() or index.is_symlink():
            raise ValueError("Invalid controller checks")
        check_receipt(receipt, _read(index) if index.exists() else None)
        return archive
    return None


def snapshot(project: Path) -> Snapshot:
    """Read the most recent run, including incomplete attempts. Never run model.py."""
    project = project.resolve()
    result = Snapshot(project, None, project.name, pending=pending(project))
    with suppress(OSError, ValueError, TypeError):
        name = _read(project / "plan.json").get("name")
        if isinstance(name, str) and name.strip():
            result.name = name

    runs = project / "runs"
    try:
        if runs.is_symlink():
            raise ValueError("Use a local runs folder")
        if not runs.exists():
            return result
        number = max((int(p.name) for p in runs.iterdir() if p.name.isdecimal()), default=0)
        if not number:
            return result
        latest = runs / f"{number:03d}"
        if latest.is_symlink():
            raise ValueError("Expected a local run directory")
        result.run = latest
        report = _read(latest / "report.json")
        schema.format_version(report, f"Run {latest.name} report.json", schema.REPORT_FORMAT)
        checks = report.get("checks", [])
        if not isinstance(checks, list) or not all(isinstance(c, dict) for c in checks):
            raise ValueError("Malformed check results")
        result.checks = checks
        failures = [f"{c.get('id')}: {c.get('detail')}" for c in checks if c.get("status") == "fail"]
        if report.get("status") != "review" or failures:
            result.status = "failed"
            result.error = "\n".join(failures) or str(
                report.get("error") or "Build failed. Rebuild to retry."
            )
            return result
        result.status = "stale"
        candidate = _candidate(project, latest)
        result.archive = approved_archive(project, latest.name, candidate)
        result.status = "approved" if result.archive else "review"
        result.candidate = candidate
    except DesignChanged as exc:
        result.error, result.freshness = str(exc), "changed"
    except EvidenceChanged as exc:
        result.error, result.missing = str(exc), exc.names
    except (OSError, ValueError, TypeError, BadZipFile, KeyError) as exc:
        result.error = str(exc)
        if result.status == "draft":
            result.status = "failed"
        elif result.status == "stale":
            # The report passed but its files could not be read back. Never treat that as current.
            result.missing = ["recorded files"]
    return result


def studies(run: Path) -> dict:
    """Optional analyses saved with a run, read as data. An unreadable file is left out."""
    found = {}
    for name in STUDIES:
        with suppress(OSError, ValueError, TypeError):
            found[name] = _read(run / f"{name}.json")
    with suppress(OSError, ValueError, TypeError):
        found["components"] = _read(run / "source" / "components.json")
    with suppress(OSError, ValueError, TypeError):
        found["simulation"] = _read(run / "simulation.json")
    return found


def summarize(result: Snapshot, surface=decision.TERMINAL) -> dict:
    """The shared result summary for a snapshot's latest run. Derived at read time, never saved."""
    plan, found = {}, {}
    if result.run:
        with suppress(OSError, ValueError, TypeError):
            plan = _read(result.run / "source" / "plan.json")
        found = studies(result.run)
    state = {
        "run": result.run.name if result.run else None,
        "candidate": result.candidate,
        "status": "review" if result.candidate else "failed",
        "checks": result.checks,
        "error": result.error,
        "pending": result.pending,
        "approved": bool(result.archive),
        "freshness": result.freshness,
        "missing": result.missing,
    }
    return decision.decide(state, plan, found, surface)


async def run(
    project: Path,
    action: str = "build",
    candidate: str | None = None,
    emit: Callable[[str], None] = lambda _: None,
    *,
    locked: bool = False,
    attempt: str | None = None,
    recipe_only: bool = False,
) -> Snapshot:
    """Stream progress, then read the verified artifacts rather than trusting model output.

    A build or approval holds the project's writer lock. Pass locked=True only while this
    process already holds it, as the design workflow does around its own builds.
    """
    if action not in ("build", "status", "approve"):
        raise RuntimeError(f"Unknown design action {action}")
    if action == "approve" and not candidate:
        raise RuntimeError("Supply the candidate ID from your review.")
    if action == "status":
        return await _helper(project, action, candidate, emit, None)
    if locked:
        if not locks.held(project):
            raise RuntimeError("The project lock must be held for this operation.")
        return await _helper(project, action, candidate, emit, project, attempt, recipe_only)
    with locks.hold(project):
        return await _helper(project, action, candidate, emit, project, attempt, recipe_only)


async def _helper(project, action, candidate, emit, owner, attempt=None, recipe_only=False):
    args = [sys.executable, "-u", str(SKILL / "scripts" / "mango.py"), action, str(project.resolve())]
    if action == "approve":
        args.extend(["--", candidate])
    # The pipe carries UTF-8 whatever the console uses. Windows would otherwise use its code page.
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    env.pop("MANGO_RECIPE_COMPILER", None)
    if recipe_only:
        env["MANGO_RECIPE_COMPILER"] = str(Path(__file__).with_name("geometry.py").resolve())
    env.pop("MANGO_BUILD_ATTEMPT", None)
    if action == "build" and attempt:
        env["MANGO_BUILD_ATTEMPT"] = attempt
    if owner is not None:
        # The helper locks on its own when an agent runs it. Here this process already holds it.
        env[locks.INHERITED] = str(owner.resolve())
    try:
        process = await asyncio.create_subprocess_exec(
            *args,
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=os.name == "posix",
            pass_fds=locks.helper_fds(owner) if owner is not None else (),
        )
    except OSError as exc:
        raise RuntimeError(f"Could not launch CAD helper: {exc}") from exc
    tail = deque(maxlen=20)
    try:
        async for data in process.stdout:
            line = data.decode("utf-8", errors="replace").strip()
            emit(line)
            tail.append(line)
        code = await process.wait()
    except BaseException:
        await stop_process(process)
        await process.communicate()
        raise
    result = await asyncio.to_thread(snapshot, project)
    if code:
        if action == "build" and any(c.get("status") == "fail" for c in result.checks):
            raise RuntimeError(result.error)
        # The helper ends a handled failure with one Stopped line. Earlier lines stay in the log.
        if tail and tail[-1].startswith("Stopped"):
            raise RuntimeError(tail[-1].removeprefix("Stopped").strip())
        raise RuntimeError(
            "\n".join(tail)[-4000:] or result.error or f"{action} exited with code {code}"
        )
    if not result.candidate or (
        action == "approve" and (result.candidate != candidate or not result.archive)
    ):
        raise RuntimeError(result.error or "Candidate changed during this operation. Check its status.")
    return result
