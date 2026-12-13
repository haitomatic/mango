"""Local workflow adapters for trusted workspaces. Jobs owns the writer lock."""

import json

from . import runner, workflow
from .jobs import Conflict, Paused, Stage


class WorkflowAdapter:
    kinds = ()
    phases = ()

    def candidate(self, project):
        return runner.snapshot(project).candidate

    def resumable(self, project, attempt):
        state = workflow.session(project)
        return (
            state.get("kind") in self.kinds
            and state.get("phase") in self.phases
            and state.get("attempt") == attempt
            and (state["phase"] != "design" or state["attempts_left"] > 0)
        )

    def recover(self, project, job):
        state = workflow.session(project)
        if state.get("kind") not in self.kinds or state.get("attempt") != job:
            return None
        result = runner.snapshot(project)
        if not result.candidate:
            return None
        report = json.loads((result.run / "report.json").read_text(encoding="utf-8"))
        if report.get("attempt") != job:
            return None
        if state.get("phase") in self.phases:
            workflow.write_session(project, {**state, "phase": "done"})
        return result.run.name

    async def execute(self, project, job, command, progress):
        workflow.clean(project)
        if command.operation == "resume":
            published = self.recover(project, command.target)
            if published:
                return published
            state = workflow.session(project)
        else:
            state = self.prepare(project, command)
        workflow.write_session(project, {**state, "attempt": job})
        try:
            result = await workflow._resume(
                project, lambda _: None, None, None, attempt=job,
                stage=lambda name: progress(Stage[name.upper()]),
            )
        except RuntimeError as exc:
            if workflow.session(project).get("phase") == "design" and self.resumable(project, job):
                raise Paused from exc
            raise
        return result.run.name


def selected_part(project, part_id):
    for part in workflow.design(project)["plan"]["parts"]:
        if part["id"] == part_id:
            return part
    raise Conflict("This version does not contain that part")


class Design(WorkflowAdapter):
    kinds = ("design", "revision")
    phases = ("design", "publish", "build")

    def __init__(self, provider=None, model=None):
        self.provider = provider
        self.model = model

    def validate(self, project, command):
        state = workflow.session(project)
        if command.operation == "create":
            if any(path.name != ".mango" for path in project.iterdir()):
                raise Conflict("Create requires an empty workspace")
        elif command.operation == "revise":
            if state.get("kind") not in self.kinds or state.get("phase") != "done":
                raise Conflict("Expected a completed design")
            if not workflow.editable(project, state):
                raise Conflict("Custom models require a separate project")
            if command.part:
                selected_part(project, command.part)
        elif command.operation == "correct":
            if (state.get("attempt") != command.target or state.get("phase") != "design"
                    or state.get("inputs") != workflow.digests(project)):
                raise Conflict("The failed request has changed")
        elif command.operation == "resume":
            if state.get("phase") in {"design", "build"}:
                if state.get("inputs") != workflow.digests(project):
                    raise Conflict("Project changed since the request was saved")

    def prepare(self, project, command):
        previous = workflow.session(project)
        provider = self.provider or previous.get("provider")
        model = self.model if self.provider else self.model or previous.get("model")
        state = workflow.design_request(command.prompt, provider, model)
        if command.operation == "correct":
            state.update(kind=previous["kind"], intent=previous["intent"] + "\n\nCorrection: " + state["request"])
            if previous.get("focus"):
                state["focus"] = previous["focus"]
        turn = command.prompt.strip()
        if command.operation == "revise":
            part = selected_part(project, command.part) if command.part else None
            if workflow.prepare_revision(project, state, part=part) is not None:
                raise Conflict("Cannot revise this model in place")
            if part:
                turn = f"{part['name']} · {turn}"
        state["turns"] = [*previous.get("turns", []), turn]
        state["replies"] = previous.get("replies", {})
        state["inputs"] = workflow.digests(project)
        return state
