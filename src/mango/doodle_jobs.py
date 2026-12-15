"""Provider-free job adapter for a fresh, trusted workflow.demo() workspace."""

import json

from . import DOODLE, drive, interfaces, proposal, reference_drive, runner
from . import project_store as store
from .design_jobs import WorkflowAdapter
from .jobs import Conflict, Paused


def _selected_plan(state, chosen):
    files = reference_drive.inputs(
        chosen["motor"], chosen["power"], chosen["driver"], version=state.get("drive_version", 1)
    )
    return json.loads(files["plan.json"])


class DriveConflict(Conflict):
    """Only the reason code crosses the Studio boundary. Details may contain local data."""

    def __init__(self, reason, detail):
        super().__init__(detail)
        self.reason = reason


class Doodle(WorkflowAdapter):
    kinds = ("demo",)
    phases = ("demo",)
    prompt = "Build the Doodle demo"

    def validate(self, project, command):
        state = store.session(project)
        revision = command.operation in {"revise", "undo"}
        if state.get("kind") != "demo" or state.get("phase") != ("done" if revision else "demo"):
            raise Conflict("Expected a pending Doodle demo")
        if revision:
            if not state.get("motor") or state.get("replacing"):
                raise Conflict("Expected a completed drive")
            self.slots(project)
        elif command.operation != "resume" and (
            command.operation != "create" or command.prompt != self.prompt or state.get("attempt")
        ):
            raise Conflict("Start a fresh Doodle demo or resume the saved attempt")
        if "motor" in state:
            try:
                reference_drive.validate_drive(project, state)
            except interfaces.InterfaceError as exc:  # The slot document, not the project, is at fault
                raise Conflict(str(exc)) from exc
            except (OSError, KeyError, ValueError, TypeError) as exc:
                raise DriveConflict("inputs", "Drive inputs changed. Start a fresh demo.") from exc
        else:
            # Doodle also executes its simulation. Check the complete set of inputs.
            for name in ("intent.txt", "plan.json", "guide.md", "model.py", "components.json", "extras"):
                expected = {
                    path.relative_to(DOODLE): path.read_bytes()
                    for path in store.iter_files(DOODLE / name)
                    if "__pycache__" not in path.parts
                }
                actual = {
                    path.relative_to(project): path.read_bytes()
                    for path in store.iter_files(project / name)
                }
                if actual != expected:
                    raise Conflict("Doodle inputs changed. Start a fresh demo.")
        if not revision:
            return
        if self.candidate(project) != command.base:
            raise DriveConflict("stale", "Refresh the candidate before changing a part")
        if command.part:
            self.check_slot(project, command)
        part, number, _ = self.requested(state, command)
        self.check_proposal(project, command.base, number, part)
        if part == "driver":
            try:
                reference_drive.cached_driver(project, number)
            except (ValueError, OSError) as exc:
                raise DriveConflict("model", "Driver model unavailable") from exc
        self.check_preserved(project, command.base, state, part, number)

    @staticmethod
    def requested(state, command):
        """The part a change or undo selects, its catalog number and, for an undo, the change it reverses."""
        current = reference_drive.selection(state)
        if command.operation == "undo":
            record = Doodle.undoable(state, command.target)
            return record["part"], record["from"], command.target
        if command.part:  # check_slot has confirmed a declared motor driver slot
            if command.prompt == current["driver"]:
                raise Conflict("Choose another driver")
            return "driver", command.prompt, None
        if command.prompt not in drive.motor_numbers() or command.prompt == current["motor"]:
            raise Conflict("Choose another supported drive motor")
        return "motor", command.prompt, None

    @staticmethod
    def undoable(state, job):
        """A recorded change that is still in effect and not yet undone."""
        changes = state.get("changes", [])
        record = next((c for c in changes if c["job"] == job), None)
        current = reference_drive.selection(state)
        if record is None or (record["status"] == "failed" and current[record["part"]] == record["from"]):
            raise Conflict("Nothing to undo for that request")  # Including a change that was never applied
        if any(c.get("undoes") == job and c["status"] == "completed" for c in changes):
            raise Conflict("That change is already undone")
        if current[record["part"]] != record["to"]:
            raise Conflict("A later change replaced this part. Undo that first.")
        return record

    @staticmethod
    def slots(project):
        """The project's declared slots, bound to its plan. A faulty slot document stops here."""
        try:
            plan = json.loads((project / "plan.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise DriveConflict("inputs", "Drive inputs changed. Start a fresh demo.") from exc
        try:
            return interfaces.bind(interfaces.doodle(), plan)
        except interfaces.InterfaceError as exc:
            raise Conflict(str(exc)) from exc

    @staticmethod
    def check_slot(project, command):
        """Offer a change only for a declared slot that the chosen part fits."""
        slot = Doodle.slots(project).get(command.part)
        if slot is None or slot.accepts != "motor_driver":
            raise Conflict("This part has no declared slot")
        try:
            drive.driver(command.prompt)
        except ValueError as exc:
            raise Conflict(str(exc)) from exc

    @staticmethod
    def check_proposal(project, base, number, part="driver"):
        """Every pre-build check must pass against the reviewed run. Unavailable ones wait for the rebuild."""
        try:
            check = reference_drive.propose if part == "driver" else reference_drive.propose_motor
            result = check(project, base, number)
        except interfaces.InterfaceError as exc:
            raise Conflict(str(exc)) from exc
        except (OSError, ValueError, KeyError) as exc:
            raise DriveConflict("stale", "Refresh the candidate before changing a part") from exc
        if result["first"]:
            raise DriveConflict("blocked", result["first"]["detail"])

    @staticmethod
    def check_preserved(project, base, state, part, number):
        """The regenerated plan must keep what the change table preserves, compared with the base run."""
        chosen = {**reference_drive.selection(state), part: number}
        try:
            before = proposal.load(project, base, measure=False).plan
        except (OSError, ValueError, KeyError) as exc:
            raise DriveConflict("stale", "Refresh the candidate before changing a part") from exc
        after = _selected_plan(state, chosen)
        changed = reference_drive.preserved(before, after, part)
        if changed:
            raise Conflict(f"Changing the {part} would also change the {' and '.join(changed)}")

    def candidate(self, project):
        """The reviewed run to change from. After a failed change, the run it started from."""
        current = runner.snapshot(project)
        if current.candidate or current.run is None:
            return current.candidate
        state = store.session(project)
        last = (state.get("changes") or [{}])[-1]
        if state.get("phase") != "done" or last.get("status") != "failed":
            return None
        number = last["base"].split("-")[0]
        if current.run.name not in {last.get("run"), number}:
            return None
        row = next((r for r in runner.history(project) if r["run"] == number), None)
        return last["base"] if row and row["candidate"] == last["base"] else None

    def prepare(self, project, command):
        state = store.session(project)
        if command.operation in {"revise", "undo"}:
            part, number, undoes = self.requested(state, command)
            before = reference_drive.selection(state)
            state.update(phase="demo", replacing=state["motor"])
            if part == "driver":
                request = f"Change driver to Pololu {number}"
                state.update(driver=number, previous_driver=before["driver"])
            else:
                request = f"Change both motors to Pololu {number}"
                state.update(motor=number)
            if undoes:
                request = f"Undo: {request[0].lower()}{request[1:]}"
            chosen = reference_drive.selection(state)
            plan = _selected_plan(state, chosen)
            # Recorded with the job: what it started from, what it must keep and exactly what it selects.
            state.update(request=request, change={
                "operation": command.operation, "part": part, "from": before[part], "to": number,
                "base": command.base, "undoes": undoes, "request": request,
                "requirements": reference_drive.requirements(plan), "selection": chosen,
                "models": reference_drive.models(chosen),
            })
        return state

    async def execute(self, project, job, command, progress):
        if command.operation in {"revise", "undo"}:
            self.validate(project, command)  # Held the lock since admission. Check again before writing.
        try:
            run = await super().execute(project, job, command, progress)
        except Exception as exc:  # A cancellation passes through: the job then resumes from its checkpoint
            if not self.settle(project, job):
                raise Paused("Inputs partly replaced. Resume to finish the change.") from exc
            raise
        self.settle(project, job, run)
        return run

    def recover(self, project, job):
        run = super().recover(project, job)
        if run:
            self.settle(project, job, run)
        else:
            self.settle(project, job, recovering=True)
        return run

    def settle(self, project, job, run=None, *, recovering=False):
        """Record a finished change with its run. A failed rebuild leaves the workspace ready to undo.
        Returns False while the change stays pending, to be finished by Resume.
        """
        state = store.session(project)
        change = state.get("change")
        if not change or state.get("attempt") != job:
            return True
        status = "completed"
        if run is None:
            newest = runner.snapshot(project)
            report = {}
            if newest.run and newest.status == "failed":
                try:
                    report = store.read_object(newest.run / "report.json")
                except (OSError, ValueError, TypeError):
                    report = {}
            if report.get("attempt") == job and not state.get("replacing"):
                run, status = newest.run.name, "failed"
            elif recovering:
                return False  # Nothing recorded yet: the job resumes from its checkpoint
            else:
                # No run. Keep whichever selection the inputs hold, before or after the change.
                status = "failed"
                settled = {k: v for k, v in state.items() if k not in {"replacing", "previous_driver"}}
                for chosen in ({**change["selection"], change["part"]: change["from"]}, change["selection"]):
                    try:
                        reference_drive.validate_drive(project, {**settled, **chosen})
                    except (OSError, KeyError, ValueError, TypeError):
                        continue
                    state = {**settled, **chosen}
                    break
                else:
                    return False  # Partly applied. The inputs stay as they are.
        state.pop("change")
        state["changes"] = [*state.get("changes", []), {**change, "job": job, "run": run, "status": status}]
        state["phase"] = "done"
        store.write_session(project, state)
        return True
