"""Generate controller evidence inside a private, unpublished run.

The outer manifest hashes this entire folder. The controller identifies the input
snapshot, never the outer manifest that will include the controller itself.
"""
import hashlib
import json

from . import control, control_replay, firmware, firmware_build, interfaces, plant, skill_module

PLAN = "source/plan.json"
PARTS = "source/components.json"
NETS = "source/extras/netlist.json"
SLOTS = "source/extras/interfaces.json"
LOAD = "source/extras/motion-load.json"
INPUTS = (PLAN, PARTS, NETS, SLOTS, LOAD, "balance.json")


def check_binding(run, hashes):
    try:
        _check_binding(run, hashes)
    except (KeyError, AttributeError, TypeError) as exc:
        raise ValueError("Incomplete controller evidence. Rebuild this version.") from exc


def _check_binding(run, hashes):
    """Tie recorded outputs to the run and its inputs, including pre-M4D.4 IDs.

    The caller already checked the manifest against the files. Only fixed paths
    are read here. A restored design can reproduce its bytes under a new run ID.
    """
    folder = run / "verification"

    def read(name):
        return json.loads((folder / name).read_bytes())

    inputs = {name: hashes[name] for name in INPUTS if name in hashes}
    index = read("index.json")
    digest = hashes["verification/inputs.json"]
    identity = index.get("input_id")
    if (index.get("run") != run.name or read("inputs.json") != inputs
            or identity not in (f"inputs-{digest[:12]}", f"{run.name}-{digest[:12]}")):
        raise ValueError("Controller evidence belongs to a different design version.")
    if index.get("result") == "unavailable":
        if any(k.startswith(("verification/control/", "verification/firmware/")) for k in hashes):
            raise ValueError("Unexpected controller files for an unavailable study.")
        return
    expected = {"candidate": identity, "manifest_sha256": digest, "files": inputs}
    for name in ("controller.json", "plant.json"):
        path = "control/" + name
        if read(path).get("source") != expected:
            raise ValueError(f"{name} belongs to a different design version.")
        copy = hashes.get("verification/firmware/" + name)
        if copy and copy != hashes["verification/" + path]:
            raise ValueError(f"Firmware uses a different {name}.")
    report = read("control/controller-report.json")
    if (report.get("candidate") != identity
            or report.get("contract_sha256") != hashes["verification/control/controller.json"]):
        raise ValueError("Replay report belongs to a different controller.")
    loop = report["closed_loop"]
    if loop["status"] == "run" and loop["plant_sha256"] != hashes["verification/control/plant.json"]:
        raise ValueError("Motor study belongs to a different model.")
    for case in report["scenarios"] + loop["cases"]:
        for key in ("trace", "world"):
            if key in case and hashes.get("verification/control/" + case[key]) != case[key + "_sha256"]:
                raise ValueError("Trace differs from its recorded study.")
    prefix = "verification/firmware/"
    if index["firmware"]["result"] != "unavailable" and prefix + "build/build.json" not in hashes:
        raise ValueError("Missing firmware build report.")
    for record, field, source in (
        ("firmware.json", "contract_sha256", "verification/control/controller.json"),
        ("build/build.json", "firmware_sha256", prefix + "firmware.json"),
    ):
        if prefix + record not in hashes:
            continue
        metadata = read("firmware/" + record)
        if metadata[field] != hashes[source]:
            raise ValueError("Firmware build belongs to a different design version.")
        for path, sha in metadata["files"].items():
            if hashes.get(prefix + path) != sha:
                raise ValueError("Firmware differs from its recorded build.")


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


def stage(run):
    """Called once before publication. Never append evidence to a saved candidate."""
    if (run / "manifest.json").exists() or (run / "attempt.json").exists():
        raise ValueError("Verification requires a new build.")
    raw = {name: (run / name).read_bytes() for name in INPUTS if (run / name).is_file()}
    if NETS not in raw:
        return None
    data = {name: json.loads(value, object_pairs_hook=interfaces.unique_pairs) for name, value in raw.items()}
    plan = data[PLAN]
    if SLOTS in data:
        slots = interfaces.slots(data[SLOTS])
        if not any(slot.accepts == "motor_driver" for slot in slots.values()):
            return None
    else:
        electronics = skill_module("electronics")
        if data[NETS].get("profile") not in (electronics.PROFILE, electronics.POWER):
            return None
        slots = interfaces.doodle()

    hashes = {name: hashlib.sha256(value).hexdigest() for name, value in raw.items()}
    listing = (json.dumps(hashes, sort_keys=True, indent=2) + "\n").encode()
    digest = hashlib.sha256(listing).hexdigest()
    source = {"candidate": f"inputs-{digest[:12]}", "manifest_sha256": digest, "files": hashes}
    out = run / "verification"
    out.mkdir()
    (out / "inputs.json").write_bytes(listing)
    index = {"format_version": 1, "run": run.name, "input_id": source["candidate"]}
    try:
        contract = control.derive(plan, data.get(PARTS), data[NETS], interfaces.bind(slots, plan), source=source)
    except control.ContractError as exc:
        index.update(result="unavailable", reason=str(exc))
    else:
        model = plant.derive(contract, plan, data[PARTS], data.get("balance.json"), data.get(LOAD))
        model["source"] = source
        report, traces = control_replay.replay(contract, model)
        control_replay.save(out / "control", contract, report, traces, model)
        compiled = _firmware(out / "firmware", contract, data[PARTS], model)
        results = (report["result"], compiled["result"])
        if "fail" in results:
            result = "fail"
        elif results == ("pass", "pass") and model["status"] == "resolved":
            result = "pass"
        else:
            result = "partial"
        index.update(result=result, controller=report["result"], plant=model["status"], firmware=compiled)
    (out / "index.json").write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
    return index
