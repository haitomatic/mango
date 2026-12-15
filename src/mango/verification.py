"""Generate controller evidence inside a private, unpublished run.

The outer manifest hashes this entire folder. The controller identifies the input
snapshot, never the outer manifest that will include the controller itself.
"""
import hashlib
import json

from . import control, control_replay, firmware, firmware_build, interfaces, plant, skill_module
from .evidence import (
    INPUTS, LOAD, NETS, PARTS, PLAN, SLOTS, check_binding, check_receipt, check_records, outcome, review, source, summary,
)

# Older callers use verification for both staging and reading. Readers can now import evidence alone.
__all__ = [
    "INPUTS", "LOAD", "NETS", "PARTS", "PLAN", "SLOTS", "check_binding", "check_receipt", "check_records",
    "controller_slots", "derive", "review", "stage", "summary",
]


def _firmware(out, contract, records, model):
    try:
        binding = firmware.bind(contract, records)
        files = firmware.generate(contract, binding, model)
    except firmware.FirmwareError as exc:
        return {"result": "unavailable", "reason": str(exc)}
    try:
        record, outputs = firmware_build.build(files)
    except firmware_build.BuildError as exc:
        firmware.save(out, files)
        return {"result": "unavailable", "reason": str(exc)}
    firmware.save(out, files, outputs)
    return {"result": record["result"], "report": "firmware/build/build.json"}


def controller_slots(data):
    """Resolve the same declared interfaces for a build and a standalone replay."""
    if SLOTS in data:
        slots = interfaces.slots(data[SLOTS])
        if not any(slot.accepts == "motor_driver" for slot in slots.values()):
            return None
    else:
        electronics = skill_module("electronics")
        if data[NETS].get("profile") not in (electronics.PROFILE, electronics.POWER):
            return None
        slots = interfaces.doodle()
    return slots


def derive(data, slots, source):
    plan = data[PLAN]
    contract = control.derive(plan, data.get(PARTS), data[NETS], interfaces.bind(slots, plan), source=source)
    model = plant.derive(contract, plan, data[PARTS], data.get("balance.json"), data.get(LOAD))
    model["source"] = source
    return contract, model


def stage(run):
    """Called once before publication. Never append evidence to a saved candidate."""
    if (run / "manifest.json").exists() or (run / "attempt.json").exists():
        raise ValueError("Verification requires a new build.")
    raw = {name: (run / name).read_bytes() for name in INPUTS if (run / name).is_file()}
    if NETS not in raw:
        return None
    data = {name: json.loads(value, object_pairs_hook=interfaces.unique_pairs) for name, value in raw.items()}
    slots = controller_slots(data)
    if slots is None:
        return None

    hashes = {name: hashlib.sha256(value).hexdigest() for name, value in raw.items()}
    listing = (json.dumps(hashes, sort_keys=True, indent=2) + "\n").encode()
    digest = hashlib.sha256(listing).hexdigest()
    binding = source(f"inputs-{digest[:12]}", digest, hashes)
    out = run / "verification"
    out.mkdir()
    (out / "inputs.json").write_bytes(listing)
    index = {"format_version": 2, "run": run.name, "input_id": binding["candidate"]}
    try:
        contract, model = derive(data, slots, binding)
    except control.ContractError as exc:
        index.update(result="unavailable", reason=str(exc))
    else:
        report, traces = control_replay.replay(contract, model)
        control_replay.save(out / "control", contract, report, traces, model)
        compiled = _firmware(out / "firmware", contract, data[PARTS], model)
        result = outcome(report["result"], model["status"], compiled["result"])
        index.update(result=result, controller=report["result"], plant=model["status"], firmware=compiled)
    (out / "index.json").write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
    return index
