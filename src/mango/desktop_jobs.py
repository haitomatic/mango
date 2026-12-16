"""Bind Studio to one existing project. The CLI checkpoint is the durable job record."""

import hashlib
import json
import os
import re
from contextlib import contextmanager, suppress
from pathlib import Path

from . import project_store as store
from . import publication, runner, studio_jobs, workflow
from .design_jobs import Design
from .doodle_jobs import Doodle
from .jobs import Conflict, Jobs, Rejection


class Unsupported(ValueError):
    """The selected folder can only be reviewed."""


def _identity(project, state):
    # Older CLI requests have no attempt ID. Bind Resume to exactly what was opened.
    if "attempt" in state:
        attempt = state["attempt"]
        if not isinstance(attempt, str) or not re.fullmatch(studio_jobs.ID, attempt):
            raise Unsupported
        return attempt
    data = [state, publication.digests(project)]
    return store.text_digest(json.dumps(data, sort_keys=True, allow_nan=False))[:32]


class ProjectDesign(Design):
    checkpoint = staticmethod(_identity)

    def inputs_match(self, project, state):
        # Legacy CLI checkpoints are bound to the inputs by _identity instead.
        return ("attempt" not in state and "inputs" not in state) or super().inputs_match(project, state)

    def validate(self, project, command):
        state = store.session(project)
        if state.get("kind") not in self.kinds or not store.editable(project, {}):
            raise Conflict("Reopen the project in review")
        super().validate(project, command)
        if command.operation in {"revise", "correct"}:
            try:
                workflow.provider_name(state.get("provider"))
            except RuntimeError as exc:
                raise Rejection("provider", "Provider unavailable") from exc


class ProjectDemo(Doodle):
    checkpoint = staticmethod(_identity)


class DesktopTransport(studio_jobs.Transport):
    def start(self):
        key = hashlib.sha256(os.fsencode(self.project)).hexdigest()[:32]
        self.jobs = Jobs(key, self.project, ":memory:", self.design or ProjectDemo())
        self.draft = Path.home() / ".mango" / "desktop" / "drafts" / key / "request.txt"
        self.last_seen = None
        self.refresh()

    def _revision(self):
        # Avoid hashing a large assembly three times during initial Studio connection.
        # This hint only affects display. Admission still verifies the full candidate.
        marker = (self.project / store.STATE).stat()
        runs = self.project / "runs"
        return (marker.st_ino, marker.st_mtime_ns, runs.stat().st_mtime_ns if runs.is_dir() else None)

    def refresh(self):
        """Import an external writer's last saved state. Never run a job on open."""
        if self.jobs.tasks or self.last_seen == self._revision():
            return
        with store.locks.hold(self.project):
            revision = self._revision()
            state = store.session(self.project)
            adapter = self.jobs.adapter
            if state.get("kind") not in adapter.kinds or (self.design and not store.editable(self.project, {})):
                raise Unsupported
            job = adapter.checkpoint(self.project, state)
            phase = state.get("phase")
            if phase in adapter.phases:
                if self.design and not {"intent", "provider", "model", "attempts_left"} <= state.keys():
                    raise Unsupported
                if adapter.resumable(self.project, job):
                    self.jobs.restore(job, "interrupted", "Progress saved")
                else:
                    self.jobs.restore(job, "failed", "Design needs a change")
            elif phase == "done":
                result = runner.snapshot(self.project)
                if result.candidate:
                    self.jobs.restore(job, "completed", "Run recorded", run=result.run.name)
                elif result.status == "failed" and result.run and not self.design:
                    self.jobs.restore(job, "failed", "Build failed")
                else:
                    raise Unsupported
            else:
                raise Unsupported
            self.last_seen = revision

    def read(self, route):
        if route == "jobs/session":
            with suppress(store.locks.Busy):
                self.refresh()
        data = super().read(route)
        if route == "jobs/session" and self.design:
            data["draft"] = ""
            with suppress(OSError, UnicodeError):
                data["draft"] = self.read_draft()
        return data

    def read_draft(self):
        if self.draft.is_symlink() or not self.draft.is_file() or self.draft.stat().st_size > 12000:
            return ""
        return self.draft.read_text(encoding="utf-8")

    def submit(self, route, body):
        if route == "jobs/draft" and self.design:
            if not isinstance(body, dict) or set(body) != {"text", "previous"}:
                raise ValueError
            if not all(isinstance(s, str) and len(s) <= 3000 and "\0" not in s for s in body.values()):
                raise ValueError
            self.draft.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with store.locks.hold(self.draft.parent):
                if self.read_draft() != body["previous"]:
                    raise Conflict("Draft changed in another window")
                if body["text"]:
                    store.write(self.draft, body["text"])
                else:
                    self.draft.unlink(missing_ok=True)
            return {}
        if route == "jobs/example" or (route == "jobs" and isinstance(body, dict)
                                       and not ({"base", "correct"} & body.keys())):
            raise Conflict("Open an existing project to edit it")
        return super().submit(route, body)

    async def shutdown(self):
        self.closed.set()
        for task in self.jobs.tasks.values():
            task.cancel()
        await super().shutdown()


@contextmanager
def editing(project):
    project = project.resolve(strict=True)
    kind = store.session(project).get("kind")
    if kind not in (*Design.kinds, *Doodle.kinds):
        raise Unsupported
    design = ProjectDesign() if kind in Design.kinds else None
    with studio_jobs._running(project.parent, design, transport_type=DesktopTransport, project=project) as transport:
        yield transport
