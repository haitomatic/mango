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

from . import SKILL
from .providers import stop_process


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


def _candidate(project: Path, latest: Path) -> str:
    # Match the skill's manifest format so browsing needs no subprocess. The
    # helper independently verifies this ID and every file again on approval.
    manifest = latest / "manifest.json"
    artifacts = {p.relative_to(latest).as_posix(): _digest(p) for p in _files(latest) if p != manifest}
    listing = manifest.read_bytes()
    if artifacts != json.loads(listing):
        raise ValueError("Candidate contents changed. Rebuild before approval.")
    inputs = ["intent.txt", "plan.json", "model.py", "guide.md"]
    if (project / "extras").exists() or (project / "extras").is_symlink():
        inputs.append("extras")
    source = {
        f"source/{p.relative_to(project).as_posix()}": _digest(p)
        for name in inputs
        for p in _files(project / name)
    }
    if source != {k: v for k, v in artifacts.items() if k.startswith("source/")}:
        raise ValueError("Design changed. Rebuild before approval.")
    return f"{latest.name}-{hashlib.sha256(listing).hexdigest()[:12]}"


def _read(path: Path) -> dict:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing or invalid {path.name}")
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict):
        raise TypeError(f"Invalid {path.name}")
    return data


def snapshot(project: Path) -> Snapshot:
    """Read the most recent run, including incomplete attempts. Never run model.py."""
    project = project.resolve()
    result = Snapshot(project, None, project.name)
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
        archive = project / "releases" / f"v{latest.name}.zip"
        if archive.parent.is_symlink() or archive.is_symlink():
            raise ValueError("Use a local releases folder")
        if archive.exists():
            with ZipFile(archive) as z:
                receipt = json.loads(z.read("approval.json"))
            if not isinstance(receipt, dict) or receipt.get("candidate") != candidate:
                raise ValueError("Release belongs to a different candidate. Rebuild.")
            result.archive = archive
        result.status = "approved" if result.archive else "review"
        result.candidate = candidate
    except (OSError, ValueError, TypeError, BadZipFile, KeyError) as exc:
        result.error = str(exc)
        if result.status == "draft":
            result.status = "failed"
    return result


async def run(
    project: Path,
    action: str = "build",
    candidate: str | None = None,
    emit: Callable[[str], None] = lambda _: None,
) -> Snapshot:
    """Stream progress, then read the verified artifacts rather than trusting model output."""
    if action not in ("build", "status", "approve"):
        raise RuntimeError(f"Unknown design action {action}")
    args = [sys.executable, "-u", str(SKILL / "scripts" / "mango.py"), action, str(project.resolve())]
    if action == "approve":
        if not candidate:
            raise RuntimeError("Supply the candidate ID from your review.")
        args.extend(["--", candidate])
    try:
        process = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=os.name == "posix",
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
        raise RuntimeError(
            "\n".join(tail)[-4000:] or result.error or f"{action} exited with code {code}"
        )
    if not result.candidate or (
        action == "approve" and (result.candidate != candidate or not result.archive)
    ):
        raise RuntimeError(result.error or "Candidate changed during this operation. Check its status.")
    return result
