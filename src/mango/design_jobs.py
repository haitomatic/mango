"""Local workflow adapters for trusted workspaces. Jobs owns the writer lock."""

from . import board_change, design_contract, providers, publication, runner, workflow
from . import project_store as store
from .jobs import Conflict, Paused, Rejection, Stage


class WorkflowAdapter:
    kinds = ()
    phases = ()

    def candidate(self, project):
        return runner.snapshot(project).candidate

    def checkpoint(self, project, state):
        return state.get("attempt")

    def resumable(self, project, attempt):
        state = store.session(project)
        return (
            state.get("kind") in self.kinds
            and state.get("phase") in self.phases
            and self.checkpoint(project, state) == attempt
            and (state["phase"] != "design" or state["attempts_left"] > 0)
        )

    def recover(self, project, job):
        state = store.session(project)
        if state.get("kind") not in self.kinds:
            return None
        result = workflow.recover_run(project, state, job)
        return result.run.name if result else None

    async def execute(self, project, job, command, progress):
        store.clean(project)
        if command.operation == "resume":
            published = self.recover(project, command.target)
            if published:
                return published
            state = store.session(project)
        else:
            state = self.prepare(project, command)
        if state["kind"] in {"design", "revision"}:
            if "inputs" not in state:
                state["inputs"] = publication.digests(project)
            state.setdefault("turns", workflow.conversation(state))
            state.setdefault("replies", {})
        store.write_session(project, {**state, "attempt": job})
        try:
            result = await workflow.resume_locked(
                project, emit=lambda _: None, attempt=job,
                stage=lambda name: progress(Stage[name.upper()]),
            )
        except RuntimeError as exc:
            if store.session(project).get("phase") == "design" and self.resumable(project, job):
                if isinstance(exc, providers.ProviderError):
                    raise Paused(providers.PROVIDER_MESSAGES[exc.code]) from exc
                raise Paused from exc
            raise
        return result.run.name


def answered_failure(project, command):
    """The recorded failure a targeted correction answers, checked against the active request."""
    try:
        found = runner.recorded_failure(project, command.attempt, command.check)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise Conflict("Refresh the failed run before correcting it") from exc
    if found["job"] != command.target:
        raise Conflict("That run belongs to another request")
    if command.part not in found["row"]["parts"]:
        raise Conflict("Select a part this failure names")
    return found


def brief(found, project):
    """The failure in words for the designer: the recorded check, and the first failing value."""
    row, failure = found["row"], found["failure"]
    text = f"Run {found['run']} failed check {row['id']}: {row['detail']}"
    if isinstance(failure, dict) and failure.get("unit") in ("mm", "deg"):

        def number(value):
            return f"{value:.6f}".rstrip("0").rstrip(".")

        text += (
            f" It first failed at {number(row['at_s'])} s, measuring {number(failure['observed'])} "
            f"{failure['unit']} against a limit of {number(failure['limit'])} {failure['unit']}."
        )
    return design_contract.redact(text, project)


def selected_part(project, part_id):
    for part in store.design(project)["plan"]["parts"]:
        if part["id"] == part_id:
            return part
    raise Conflict("This version does not contain that part")


class Design(WorkflowAdapter):
    supports_swap = True
    kinds = ("design", "revision")
    phases = store.DESIGN_PHASES

    def __init__(self, provider=None, model=None):
        self.provider = provider
        self.model = model

    def validate(self, project, command):
        state = store.session(project)
        if command.operation == "create":
            if any(path.name != ".mango" for path in project.iterdir()):
                raise Conflict("Create requires an empty workspace")
        elif command.operation == "revise":
            if state.get("kind") not in self.kinds or state.get("phase") != "done":
                raise Conflict("Expected a completed design")
            if not store.editable(project, state):
                raise Conflict("Custom models require a separate project")
            if command.part:
                selected_part(project, command.part)
        elif command.operation == "correct":
            if (self.checkpoint(project, state) != command.target or state.get("phase") != "design"
                    or not self.inputs_match(project, state)):
                raise Conflict("The failed request has changed")
            if command.attempt:
                answered_failure(project, command)
                selected_part(project, command.part)
        elif command.operation == "resume":
            if state.get("phase") in {"design", "build"}:
                if not self.inputs_match(project, state):
                    raise Conflict("Project changed since the request was saved")
        elif command.operation in {"swap", "undo"}:
            board_change.prepare(project, command)
        if command.operation in {"create", "revise", "correct"} or (
            command.operation == "resume" and state.get("phase") == "design"
        ):
            preferred = self.provider or state.get("provider")
            try:
                workflow.provider_name(preferred)
            except RuntimeError as exc:
                raise Rejection("provider", "Provider unavailable") from exc

    def inputs_match(self, project, state):
        return state.get("inputs") == publication.digests(project)

    def prepare(self, project, command):
        if command.operation in {"swap", "undo"}:
            return board_change.prepare(project, command)
        previous = store.session(project)
        provider = self.provider or previous.get("provider")
        model = self.model if self.provider else self.model or previous.get("model")
        state = workflow.design_request(command.prompt, provider, model)
        turn = command.prompt.strip()
        if command.operation == "correct" and previous.get("circuit_files"):
            state["circuit_files"] = previous["circuit_files"]
        if command.operation == "correct" and command.attempt:
            # A repair of one recorded failure: the same limits, the failure as its diagnostic.
            found = answered_failure(project, command)
            part = selected_part(project, command.part)
            request = (
                f"Correction for part {part['id']} ({part['name']}) after check {command.check} failed in "
                f"run {found['run']}: {state['request']}"
                "\nRetain stable IDs and preserve unrelated parts. Adjust mating parts only as needed."
            )
            state.update(kind=previous["kind"], intent=previous["intent"] + "\n\n" + request,
                         focus=part["id"], issue=brief(found, project), criteria=previous.get("criteria"),
                         corrects={"run": found["run"], "attempt": command.attempt, "check": command.check})
            turn = f"{part['name']} · {turn}"
        elif command.operation == "correct":
            state.update(kind=previous["kind"], intent=previous["intent"] + "\n\nCorrection: " + state["request"])
            if previous.get("focus"):
                state["focus"] = previous["focus"]
        if command.operation == "revise":
            part = selected_part(project, command.part) if command.part else None
            if workflow.prepare_revision(project, state, part=part) is not None:
                raise Conflict("Cannot revise this model in place")
            if part:
                turn = f"{part['name']} · {turn}"
        state["turns"] = [*workflow.conversation(previous), turn]
        state["replies"] = previous.get("replies", {})
        if command.measurements:
            state["measurements"] = command.measurements
        state["inputs"] = publication.digests(project)
        return state
