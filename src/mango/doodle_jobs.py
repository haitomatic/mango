"""Provider-free job adapter for a fresh, trusted workflow.demo() workspace."""

from . import DOODLE, drive, reference_drive, runner, workflow
from .design_jobs import WorkflowAdapter
from .jobs import Conflict


class Doodle(WorkflowAdapter):
    kinds = ("demo",)
    phases = ("demo",)
    prompt = "Build the Doodle demo"

    def validate(self, project, command):
        state = workflow.session(project)
        revision = command.operation == "revise"
        if state.get("kind") != "demo" or state.get("phase") != ("done" if revision else "demo"):
            raise Conflict("Expected a pending Doodle demo")
        if revision:
            if not state.get("motor") or state.get("replacing"):
                raise Conflict("Expected a completed drive")
            if command.part == "driver":
                if command.prompt == state.get("driver", "2130"):
                    raise Conflict("Choose another driver")
                try:
                    reference_drive.cached_driver(project, command.prompt)
                except (ValueError, OSError) as exc:
                    raise Conflict("Driver model unavailable") from exc
            elif command.part or command.prompt not in drive.motor_numbers() or command.prompt == state["motor"]:
                raise Conflict("Choose another supported drive motor")
        elif command.operation != "resume" and (
            command.operation != "create" or command.prompt != self.prompt or state.get("attempt")
        ):
            raise Conflict("Start a fresh Doodle demo or resume the saved attempt")
        if "motor" in state:
            try:
                reference_drive.validate_drive(project, state)
            except (OSError, KeyError, ValueError, TypeError) as exc:
                raise Conflict("Drive inputs changed. Start a fresh demo.") from exc
            return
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
        state = workflow.session(project)
        if command.operation == "revise":
            state.update(phase="demo", replacing=state["motor"])
            if command.part == "driver":
                state.update(driver=command.prompt, previous_driver=state.get("driver", "2130"),
                             request=f"Change driver to Pololu {command.prompt}")
            else:
                state.update(motor=command.prompt, request=f"Change both motors to Pololu {command.prompt}")
        return state
