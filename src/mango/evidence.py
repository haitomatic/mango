"""Read and validate sealed controller evidence without running a simulation or a compiler.

The project and ZIP readers verify file bytes against the outer manifest first.
Only known record paths are opened here. References in a report are checked
against that manifest and never used to open files.
"""

import json

from .interfaces import unique_pairs

PLAN = "source/plan.json"
PARTS = "source/components.json"
NETS = "source/extras/netlist.json"
SLOTS = "source/extras/interfaces.json"
LOAD = "source/extras/motion-load.json"
INPUTS = (PLAN, PARTS, NETS, SLOTS, LOAD, "balance.json")


def outcome(controller, model, compiled):
    if "fail" in (controller, compiled):
        return "fail"
    if controller == compiled == "pass" and model == "resolved":
        return "pass"
    return "partial"


def summary(index):
    """Only portable outcomes belong in the browser and approval record."""
    fields = {"input_id": index["input_id"], "result": index["result"]}
    if index["result"] != "unavailable":
        fields.update(controller=index["controller"], plant=index["plant"], firmware=index["firmware"]["result"])
    return fields


def check_receipt(receipt, index):
    # Version 1 approvals predate the verification field.
    if index is None:
        valid = "verification" not in receipt
    elif index["format_version"] == 1 and "verification" not in receipt:
        return
    else:
        valid = receipt.get("verification") == summary(index)
    if not valid:
        raise ValueError("Approval does not match the recorded controller checks.")


def review(run, hashes):
    index = check_binding(run, hashes)
    if index["result"] == "fail":
        raise ValueError("Controller checks failed. Review this version before approval.")
    return summary(index)


def check_binding(run, hashes):
    def read_json(name):
        return json.loads((run / name).read_bytes(), object_pairs_hook=unique_pairs)

    return check_records(run.name, hashes, read_json)


def input_hashes(hashes):
    """Select exactly the model inputs covered by the nested verification identity."""
    return {name: hashes[name] for name in INPUTS if name in hashes}


def source(identity, digest, inputs):
    return {"candidate": identity, "manifest_sha256": digest, "files": inputs}


def _cases_result(cases):
    if not cases or any(case["result"] not in ("pass", "fail") for case in cases):
        raise ValueError("Incomplete controller scenarios.")
    return "pass" if all(case["result"] == "pass" for case in cases) else "fail"


def _check_results(index, report, model, compiled):
    loop = report["closed_loop"]
    controller = _cases_result(report["scenarios"])
    if model == "resolved":
        if loop["status"] != "run" or loop["result"] != _cases_result(loop["cases"]):
            raise ValueError("Motor results disagree with the recorded cases.")
        if loop["result"] == "fail":
            controller = "fail"
    elif model != "unresolved" or loop["status"] != "skipped" or loop["cases"]:
        raise ValueError("Motor study does not match the model.")
    if (controller != report["result"] or controller != index["controller"]
            or model != index["plant"] or compiled not in ("pass", "fail", "unavailable")
            or index["result"] != outcome(controller, model, compiled)):
        raise ValueError("Controller results disagree with the recorded checks.")


def _check_traces(hashes, report):
    """Every scenario must name its own controller trace and every motor case a world trace too."""
    expected = set()

    def check(case, key, name):
        path = "verification/control/" + name
        if case.get(key) != name or path in expected or path not in hashes or hashes[path] != case.get(key + "_sha256"):
            raise ValueError(f"Trace differs from its recorded study: {name}")
        expected.add(path)

    for case in report["scenarios"]:
        check(case, "trace", f"traces/{case['name']}.csv")
    for case in report["closed_loop"]["cases"]:
        stem = f"traces/plant-{case['name']}"
        check(case, "trace", stem + ".csv")
        check(case, "world", stem + "-world.csv")
    if expected != {path for path in hashes if path.startswith("verification/control/traces/")}:
        raise ValueError("Trace inventory differs from the recorded studies.")


def _check_controller(index, hashes, read, expected):
    records = {}
    for name in ("controller.json", "plant.json"):
        path = "control/" + name
        records[name] = read(path)
        if records[name].get("source") != expected:
            raise ValueError(f"{name} belongs to a different design version.")
        copy = hashes.get("verification/firmware/" + name)
        if copy and copy != hashes["verification/" + path]:
            raise ValueError(f"Firmware uses a different {name}.")
    report = read("control/controller-report.json")
    if (report.get("candidate") != expected["candidate"]
            or report.get("contract_sha256") != hashes["verification/control/controller.json"]):
        raise ValueError("Replay report belongs to a different controller.")
    loop = report["closed_loop"]
    if loop["status"] == "run" and loop["plant_sha256"] != hashes["verification/control/plant.json"]:
        raise ValueError("Motor study belongs to a different model.")
    _check_traces(hashes, report)
    _check_results(index, report, records["plant.json"]["status"], index["firmware"]["result"])


def _check_firmware(hashes, read, compiled):
    prefix = "verification/firmware/"
    built = prefix + "build/build.json" in hashes
    if built != (compiled != "unavailable"):
        raise ValueError("Firmware build report does not match the recorded checks.")
    if any(key.startswith(prefix) for key in hashes) and prefix + "firmware.json" not in hashes:
        raise ValueError("Missing firmware metadata.")
    for record, field, source in (
        ("firmware.json", "contract_sha256", "verification/control/controller.json"),
        ("build/build.json", "firmware_sha256", prefix + "firmware.json"),
    ):
        if prefix + record not in hashes:
            continue
        metadata = read("firmware/" + record)
        if record == "build/build.json":
            host = metadata["host"]
            if metadata["result"] != compiled or (compiled == "pass" and (
                    host["result"] != "pass" or _cases_result(host["scenarios"]) != "pass")):
                raise ValueError("Firmware result differs from its build.")
        if metadata[field] != hashes[source]:
            raise ValueError("Firmware build belongs to a different design version.")
        for path, sha in metadata["files"].items():
            if hashes.get(prefix + path) != sha:
                raise ValueError("Firmware differs from its recorded build.")


def check_records(number, hashes, read_json):
    """Apply the same validation and diagnostics to a project directory or a standalone ZIP."""
    def read(name):
        path = "verification/" + name
        if path not in hashes:
            raise ValueError(f"Missing controller record: {name}")
        return read_json(path)

    try:
        index, expected = _check_inputs(number, hashes, read)
        if index["result"] == "unavailable":
            if any(k.startswith(("verification/control/", "verification/firmware/")) for k in hashes):
                raise ValueError("Unexpected controller files for an unavailable study.")
        else:
            _check_controller(index, hashes, read, expected)
            _check_firmware(hashes, read, index["firmware"]["result"])
        return index
    except (KeyError, AttributeError, TypeError) as exc:
        raise ValueError("Incomplete controller evidence. Rebuild this version.") from exc


def _check_inputs(number, hashes, read):
    """Accept both content-based identities and the original run-prefixed IDs."""
    inputs = input_hashes(hashes)
    if "verification/index.json" not in hashes:
        raise ValueError("Missing controller checks.")
    index = read("index.json")
    if index["format_version"] not in (1, 2):
        raise ValueError("Unsupported controller evidence version.")
    digest = hashes["verification/inputs.json"]
    identity = index.get("input_id")
    if (index.get("run") != number or read("inputs.json") != inputs
            or identity not in (f"inputs-{digest[:12]}", f"{number}-{digest[:12]}")):
        raise ValueError("Controller evidence belongs to a different design version.")
    return index, source(identity, digest, inputs)
