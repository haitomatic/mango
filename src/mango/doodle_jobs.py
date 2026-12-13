"""Provider-free job adapter for a fresh, trusted workflow.demo() workspace."""

import json

from . import DOODLE, runner, workflow
from .jobs import Conflict, Stage


class Doodle:
    prompt = "Build the Doodle demo"

    def validate(self, project, command):
        state = workflow.session(project)
        if state.get("kind") != "demo" or state.get("phase") != "demo":
            raise Conflict("Expected a pending Doodle demo")
        if command.operation != "resume" and (
            command.operation != "create" or command.prompt != self.prompt or state.get("attempt")
        ):
            raise Conflict("Start a fresh Doodle demo or resume the saved attempt")
        # Doodle also executes its simulation. Check the complete set of inputs.
        for name in ("intent.txt", "plan.json", "guide.md", "model.py", "components.json", "extras"):
            expected = {
                path.relative_to(DOODLE): path.read_bytes()
                for path in runner._files(DOODLE / name)
                if "__pycache__" not in path.parts
            }
            actual = {
                path.relative_to(project): path.read_bytes()
                for path in runner._files(project / name)
            }
            if actual != expected:
                raise Conflict("Doodle inputs changed. Start a fresh demo.")

    def candidate(self, project):
        return runner.snapshot(project).candidate

    def resumable(self, project, attempt):
        state = workflow.session(project)
        return state.get("phase") == "demo" and state.get("attempt") == attempt

    def recover(self, project, job):
        state = workflow.session(project)
        if state.get("kind") != "demo" or state.get("attempt") != job:
            return None
        result = runner.snapshot(project)
        if not result.candidate:
            return None
        report = json.loads((result.run / "report.json").read_text(encoding="utf-8"))
        if report.get("attempt") != job:
            return None
        if state.get("phase") == "demo":
            workflow.write_session(project, {**state, "phase": "done"})
        return result.run.name

    async def execute(self, project, job, command, progress):
        workflow.clean(project)
        if command.operation == "resume":
            published = self.recover(project, command.target)
            if published:
                return published
        workflow.write_session(project, {**workflow.session(project), "attempt": job})
        progress(Stage.CAD)
        result = await workflow._resume(project, lambda _: None, None, None, attempt=job)
        return result.run.name
