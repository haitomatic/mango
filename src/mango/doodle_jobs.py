"""Provider-free job adapter for a fresh, trusted workflow.demo() workspace."""

from . import DOODLE, runner, workflow
from .design_jobs import WorkflowAdapter
from .jobs import Conflict


class Doodle(WorkflowAdapter):
    kinds = ("demo",)
    phases = ("demo",)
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

    def prepare(self, project, command):
        return workflow.session(project)
