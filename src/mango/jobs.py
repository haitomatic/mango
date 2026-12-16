"""Local design attempts. One service per bound project on a single event loop."""

import asyncio
import hashlib
import json
import sqlite3
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from .project_store import locks


class Conflict(ValueError):
    """Refresh the displayed state before issuing a new command."""


class Rejection(Conflict):
    """Only the reason code crosses the Studio boundary. Details may contain local data."""

    def __init__(self, reason, detail):
        super().__init__(detail)
        self.reason = reason


class Paused(RuntimeError):
    """The adapter retained a checkpoint for explicit retry. A message says what the retry finishes."""


class Stage(StrEnum):
    REQUIREMENTS = "Reading requirements"
    CAD = "Building geometry"
    ELECTRONICS = "Checking electronics"
    CHECKS = "Verifying design"
    REPAIR = "Revising design"


@dataclass(frozen=True)
class Command:
    project: str
    request: str
    operation: str
    prompt: str = ""
    base: str = ""
    target: str = ""
    part: str = ""
    attempt: str = ""  # A targeted correction names the failed run's attempt ID, a failed check and a part
    check: str = ""
    measurements: str = ""


@dataclass(frozen=True)
class Event:
    job: str
    sequence: int
    kind: str
    state: str
    stage: str | None
    message: str
    run: str | None


class Adapter(Protocol):
    """All calls run under the writer lock. Return only recorded run numbers."""

    def validate(self, project: Path, command: Command) -> None: ...
    def recover(self, project: Path, job: str) -> str | None: ...
    def candidate(self, project: Path) -> str | None: ...
    def resumable(self, project: Path, attempt: str) -> bool: ...
    async def execute(
        self, project: Path, job: str, command: Command, progress: Callable[[Stage], None]
    ) -> str: ...


class Jobs:
    def __init__(self, project_id: str, project: Path, journal: Path | str, adapter: Adapter):
        self.project_id = project_id
        self.project = project.resolve(strict=not getattr(adapter, "reserves_folder", False))
        self.adapter = adapter
        self.tasks: dict[str, asyncio.Task] = {}
        # The caller supplies a private service database outside the workspace.
        self.db = sqlite3.connect(journal)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS commands (
                project TEXT, request TEXT, digest TEXT, operation TEXT,
                job TEXT, parent TEXT, PRIMARY KEY(project, request)
            );
            CREATE INDEX IF NOT EXISTS commands_by_job ON commands(project, job);
            CREATE TABLE IF NOT EXISTS events (
                job TEXT, sequence INTEGER, kind TEXT, state TEXT,
                stage TEXT, message TEXT, run TEXT, PRIMARY KEY(job, sequence)
            );
        """)

    def restore(self, job, state, message, *, run=None):
        """Expose a saved project checkpoint to a new session without scheduling it."""
        if self.tasks or state not in {"interrupted", "completed", "failed"}:
            raise Conflict("Cannot restore an active job")
        if self.latest_job() == job:
            current = self.status(job)
            if (current.state, current.run) == (state, run):
                return
        with self.db:
            # Internal receipts cannot collide with a client request ID.
            self.db.execute(
                "INSERT INTO commands VALUES (?, ?, '', 'checkpoint', ?, '')",
                (self.project_id, "@" + uuid4().hex, job),
            )
            self._record(job, state, message, run=run)

    def latest_job(self) -> str | None:
        # A stop before execution writes no checkpoint. Keep the previous request
        # addressable (including a failed correction or a resumable parent).
        row = self.db.execute(
            """SELECT job FROM commands AS c
               WHERE project = ? AND operation != 'stop'
               AND NOT (
                   operation != 'checkpoint'
                   AND EXISTS (SELECT 1 FROM events WHERE job = c.job AND state = 'interrupted')
                   AND NOT EXISTS (SELECT 1 FROM events WHERE job = c.job AND state = 'running')
               )
               ORDER BY c.rowid DESC LIMIT 1""",
            (self.project_id,),
        ).fetchone()
        return row[0] if row else None

    def events(self, job: str, after: int = 0) -> list[Event]:
        rows = self.db.execute(
            """SELECT * FROM events WHERE job = ? AND sequence > ?
               AND EXISTS (SELECT 1 FROM commands WHERE project = ? AND job = ?)
               ORDER BY sequence""",
            (job, after, self.project_id, job),
        )
        return [Event(*row) for row in rows]

    def status(self, job: str) -> Event:
        row = self.db.execute(
            """SELECT * FROM events WHERE job = ?
               AND EXISTS (SELECT 1 FROM commands WHERE project = ? AND job = ?)
               ORDER BY sequence DESC LIMIT 1""",
            (job, self.project_id, job),
        ).fetchone()
        if not row:
            raise Conflict("Unknown job")
        return Event(*row)

    def _record(self, job, state, message, *, stage=None, run=None):
        self.db.execute(
            """INSERT INTO events
               SELECT ?, COALESCE(MAX(sequence), 0) + 1, ?, ?, ?, ?, ?
               FROM events WHERE job = ?""",
            (job, "stage" if stage else "state", state, stage, message, run, job),
        )

    def submit(self, command: Command) -> str:
        """Admit synchronously so no task can race the candidate check."""
        if command.project != self.project_id or not command.request:
            raise Conflict("Invalid project or request")
        loop = asyncio.get_running_loop()
        op = command.operation
        if op in {"resume", "stop"}:
            if not command.target or command.prompt or command.base:
                raise Conflict("Expected only a target job")
        elif op == "undo":
            if not command.target or not command.base or command.prompt:
                raise Conflict("An undo names a change and the current candidate")
        elif op == "correct":
            if not command.target or not command.prompt.strip() or command.base:
                raise Conflict("Expected a correction and failed job")
            if len({bool(command.attempt), bool(command.check), bool(command.part)}) != 1:
                raise Conflict("A targeted correction names a failed run, a check and a part")
        elif command.target or (op == "create" and command.base):
            raise Conflict("Unexpected job or candidate")
        if (command.attempt or command.check) and op != "correct":
            raise Conflict("Only a correction answers a failed run")
        payload = [op, command.prompt, command.base, command.target]
        if command.part:
            if op not in {"revise", "correct", "swap"}:
                raise Conflict("Select a part on a saved design")
            payload.append(command.part)
        if command.attempt:
            payload += [command.attempt, command.check]
        if command.measurements:
            if op not in {"create", "revise", "correct"}:
                raise Conflict("Measurements require a design request")
            payload.append({"measurements": command.measurements})
        digest = hashlib.sha256(json.dumps(payload).encode()).hexdigest()
        with ExitStack() as owner:
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                prior = self.db.execute(
                    "SELECT digest, job FROM commands WHERE project = ? AND request = ?",
                    (self.project_id, command.request),
                ).fetchone()
                if prior:
                    if prior[0] != digest:
                        raise Conflict("Request ID already used for another command")
                    return prior[1]

                if op == "stop":
                    job = command.target
                    if job not in self.tasks or self.status(job).state == "stopping":
                        raise Conflict("Job is not active")
                    running = self.status(job).state == "running"
                    self._record(job, "stopping", "Stopping")
                else:
                    if op == "create" and getattr(self.adapter, "reserves_folder", False):
                        self.adapter.reserve(self.project, command, owner)
                    owner.enter_context(locks.hold(self.project))
                    if self._unfinished():
                        raise Conflict("Recover unfinished jobs before starting work")
                    self._validate(command)
                    job = uuid4().hex
                    self._record(job, "queued", "Queued")
                self.db.execute(
                    "INSERT INTO commands VALUES (?, ?, ?, ?, ?, ?)",
                    (self.project_id, command.request, digest, op, job, command.target),
                )
            if op == "stop":
                # A queued coroutine must enter its cleanup scope before cancellation.
                if running:
                    self.tasks[job].cancel()
            else:
                held = owner.pop_all()
                task = loop.create_task(self._run(job, command, held))
                self.tasks[job] = task

                def release_if_unstarted(done):
                    if done.cancelled():
                        held.close()
                        self.tasks.pop(job, None)
                        with self.db:
                            self._record(job, "interrupted", "Interrupted")

                task.add_done_callback(release_if_unstarted)
            return job

    def _unfinished(self):
        rows = self.db.execute(
            """SELECT job FROM commands WHERE project = ? AND operation != 'stop'
               AND (SELECT state FROM events WHERE events.job = commands.job
                    ORDER BY sequence DESC LIMIT 1) IN ('queued', 'running', 'stopping')""",
            (self.project_id,),
        )
        return [row[0] for row in rows]

    def recover(self):
        """Reconcile abandoned admissions before accepting new work. Never start a build."""
        with locks.hold(self.project), self.db:
            for job in self._unfinished():
                run = self.adapter.recover(self.project, job)
                if run:
                    self._record(job, "completed", "Run recovered", run=run)
                elif self.adapter.resumable(self.project, job):
                    self._record(job, "interrupted", "Checkpoint saved. Resume to continue.")
                else:
                    self._record(job, "failed", "No matching checkpoint. Start a new request.")

    def _validate(self, command: Command):
        self.adapter.validate(self.project, command)
        if command.operation == "correct":
            if self.latest_job() != command.target or self.status(command.target).state != "failed":
                raise Conflict("Refresh the failed design before correcting it")
            return
        if command.operation == "resume":
            if self.status(command.target).state != "interrupted" or not self.adapter.resumable(
                self.project, command.target
            ):
                raise Conflict("No matching checkpoint")
            return
        if command.operation == "undo":
            if self.adapter.candidate(self.project) != command.base:
                raise Conflict("Refresh the candidate before undoing")
            return
        if command.operation == "swap":
            if not command.part or not command.base or not getattr(self.adapter, "supports_swap", False):
                raise Conflict("Expected a managed driver slot")
            return
        if command.operation not in {"create", "revise"} or not command.prompt.strip():
            raise Conflict("Expected a design prompt")
        current = self.adapter.candidate(self.project)
        if command.operation == "revise":
            if not command.base or current != command.base:
                raise Conflict("Refresh the candidate before revising")
        elif current is not None:
            raise Conflict("Project already has a candidate")

    async def _run(self, job: str, command: Command, owner: ExitStack):
        def progress(stage: Stage):
            if self.status(job).state == "running":
                with self.db:
                    self._record(job, "running", stage.value, stage=stage.name.lower())

        try:
            with owner:
                if self.status(job).state == "stopping":
                    raise asyncio.CancelledError
                with self.db:
                    self._record(job, "running", "Working")
                run = await self.adapter.execute(self.project, job, command, progress)
                if not run.isascii() or not run.isdigit():
                    raise ValueError("Invalid run number")
        except Paused as exc:
            with self.db:
                self._record(job, "interrupted", str(exc) or "Provider unavailable. Resume to retry.")
        except asyncio.CancelledError:
            with self.db:
                self._record(job, "interrupted", "Interrupted")
        except Exception:
            with self.db:
                self._record(job, "failed", "Design job failed")
        else:
            with self.db:
                self._record(job, "completed", "Run recorded", run=run)
        finally:
            self.tasks.pop(job, None)
