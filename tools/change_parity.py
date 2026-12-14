#!/usr/bin/env python3
"""Change a real-CAD Doodle Power workspace, undo the changes and compare every result with a fresh build.

    uv run --frozen python tools/change_parity.py --cad-dir DIR --out DIR

Drives the Studio job service the way the browser does:
build, change the driver, change the motors, undo the motors, then undo the driver. A further driver
change is stopped while the CAD helper runs, then resumed. Each resulting run is compared with a project
built directly from the same selection. Only these may differ: timestamps, run and job IDs, the digests
derived from them, and the order in which OpenCASCADE writes colour styles into the STEP. Every solid
must keep its geometry and colour. The approved ZIP after the driver change must hold only the selected
geometry and wiring that matches its netlist.

DIR for --cad-dir holds the manufacturer CAD files listed in docs/GUIDE.md. Projects, timings and
parity.json are written under --out. The exit status is non-zero when a check fails.
"""

import argparse
import asyncio
import csv
import hashlib
import io
import json
import re
import sys
import time
import zipfile
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from mango import reference_drive, runner, skill_module, studio_release, workflow  # noqa: E402
from mango.doodle_jobs import Doodle  # noqa: E402
from mango.studio_jobs import managed  # noqa: E402

ENTITY = re.compile(rb"#(\d+)\s*=\s*(.*?);\s*(?=#\d+\s*=|ENDSEC)", re.S)
STYLED = re.compile(rb"(OVER_RIDING_)?STYLED_ITEM\('[^']*',\(([#\d,\s]+)\),#(\d+)")
# Presentation entities. OpenCASCADE orders these by an address-based hash, so only their meaning is compared.
STYLE = (b"STYLED_ITEM", b"OVER_RIDING_STYLED_ITEM", b"PRESENTATION_STYLE", b"SURFACE_STYLE", b"SURFACE_SIDE_STYLE",
         b"FILL_AREA", b"COLOUR_RGB", b"MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION", b"CURVE_STYLE",
         b"DRAUGHTING_PRE_DEFINED")


def step(data):
    """A STEP file without its timestamp: every geometry entity, and the colour each solid shows."""
    header, _, body = data.partition(b"DATA;")
    header = re.sub(rb"FILE_NAME\('([^']*)','[^']*'", rb"FILE_NAME('\1',''", header)
    entities = {int(m[1]): b" ".join(m[2].split()) for m in ENTITY.finditer(body)}
    geometry = {k: v for k, v in entities.items() if not v.startswith(STYLE)}
    colours = []
    for value in entities.values():
        match = STYLED.match(value)
        if not match:
            continue
        stack, seen, colour = [int(x) for x in re.findall(rb"#(\d+)", match[2])], set(), None
        while stack and colour is None:
            key = stack.pop()
            if key not in seen:
                seen.add(key)
                if entities[key].startswith((b"COLOUR_RGB", b"DRAUGHTING_PRE_DEFINED_COLOUR")):
                    colour = entities[key]
                else:
                    stack.extend(int(x) for x in re.findall(rb"#(\d+)", entities[key]))
        colours.append((bool(match[1]), int(match[3]), colour))
    return header, geometry, sorted(colours)


def derived(value):
    """Replace digests of the STEP, which follow from its timestamp, wherever a JSON file records them."""
    if isinstance(value, dict):
        return {k: "derived" if k == "assembly.step" else derived(v) for k, v in value.items()}
    if isinstance(value, list):
        return [derived(v) for v in value]
    return value


def canonical(name, data):
    if name.endswith(".step"):
        return step(data)
    if name == "verification/index.json":
        index = json.loads(data)
        index.pop("run")  # The version number is local. Input identity and verdicts must match.
        return index
    if name == "report.json":
        report = json.loads(data)
        report.pop("attempt", None)  # The job ID
        return report
    if name == "simulation.json":
        return derived(json.loads(data))
    if name in ("preview.html", "review.md"):
        return re.sub(rb"Run \d{3,}", b"Run #", data)
    if name == "manifest.json":
        return sorted(json.loads(data))  # Digests follow from the files compared here
    return data


def files(run):
    return {p.relative_to(run).as_posix(): p.read_bytes() for p in runner._files(run)}


def compare(run, fresh):
    """Names of files that differ beyond timestamps, IDs and colour-style order."""
    a, b = files(run), files(fresh)
    return sorted(name for name in a.keys() | b.keys()
                  if name not in a or name not in b or canonical(name, a[name]) != canonical(name, b[name]))


class Check:
    def __init__(self):
        self.rows = []

    def __call__(self, name, ok, detail=""):
        self.rows.append({"check": name, "ok": bool(ok), "detail": str(detail)})
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  ·  {detail}" if detail != "" else ""), flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cad-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    out, cad = args.out.resolve(), args.cad_dir.resolve()
    out.mkdir(parents=True, exist_ok=True)
    check, steps = Check(), []
    electronics = skill_module("electronics")

    with managed(root=out / "studio", cad_dir=cad, power=True) as trial:
        project = trial.project

        def submit(route, body):
            return trial.call(trial.submit, route, {"request": uuid4().hex, **body})["job"]

        def wait(job):
            while True:
                event = trial.call(trial.jobs.status, job)
                if event.state in {"completed", "failed", "interrupted"}:
                    return event
                time.sleep(0.5)

        def step_(label, body, selection):
            base = Doodle().candidate(project)
            started = time.monotonic()
            job = submit("jobs", {**body, "base": base} if body else {})
            event = wait(job)
            seconds = round(time.monotonic() - started, 1)
            steps.append({"step": label, "job": job, "run": event.run, "state": event.state, "seconds": seconds,
                          "selection": selection})
            check(f"{label}: run {event.run} completed in {seconds} s", event.state == "completed", event.message)
            return job

        print("== Change and undo through the Studio job service", flush=True)
        step_("first build", {}, ("5133", "2130"))
        driver = step_("change driver", {"driver": "2135"}, ("5133", "2135"))
        candidate = runner.snapshot(project).candidate
        studio_release.release(trial, {"candidate": candidate}, download=False)
        bundle = zipfile.ZipFile(io.BytesIO(studio_release.release(trial, {"candidate": candidate}, download=True)))
        motor = step_("change motors", {"motor": "5135"}, ("5135", "2135"))
        step_("undo motors", {"undo": motor}, ("5133", "2135"))
        step_("undo driver", {"undo": driver}, ("5133", "2130"))

        print("== The approved ZIP after the driver change", flush=True)
        names = bundle.namelist()
        selected = reference_drive.driver("2135")["step_sha256"]
        steps_in_zip = sorted(n for n in names if n.endswith(".step") and n != "assembly.step")
        check("only the selected geometry", steps_in_zip == ["source/extras/driver.step", "source/extras/motor.step",
                                                              "source/extras/regulator.step"], steps_in_zip)
        check("the driver STEP is the 2135", hashlib.sha256(bundle.read("source/extras/driver.step")).hexdigest()
              == selected)
        nets = json.loads(bundle.read("source/extras/netlist.json"))["nets"]
        rows = list(csv.reader(io.StringIO(bundle.read("connections.csv").decode("utf-8"))))
        check("connections.csv matches the netlist", rows == electronics.connections(nets))
        wiring = bundle.read("wiring.svg").decode("utf-8")
        check("wiring.svg matches the netlist", wiring == electronics.schematic(nets))
        archive = project / "releases" / f"v{candidate.split('-')[0]}.zip"
        check("the approval stays with its run after both undos",
              runner.approved_archive(project, candidate.split("-")[0], candidate) == archive)

        print("== Stop a change while the CAD helper runs, then resume", flush=True)
        before = sorted(p.name for p in (project / "runs").iterdir())
        job = submit("jobs", {"driver": "2135", "base": Doodle().candidate(project)})
        staging = project / "runs" / ".staging"
        while not staging.exists():
            time.sleep(0.2)
        time.sleep(15)  # Well into generation
        submit(f"jobs/{job}/stop", {})
        event = wait(job)
        check("the stopped build publishes nothing", event.state == "interrupted"
              and sorted(p.name for p in (project / "runs").iterdir() if p.name != ".staging") == before)
        started = time.monotonic()
        resumed = wait(submit(f"jobs/{job}/resume", {}))
        steps.append({"step": "resume driver change", "job": job, "run": resumed.run, "state": resumed.state,
                      "seconds": round(time.monotonic() - started, 1), "selection": ("5133", "2135")})
        check(f"resumed into run {resumed.run}", resumed.state == "completed" and not staging.exists(), resumed.message)

    print("== Fresh builds with the same selections", flush=True)
    fresh = {}
    for selection in sorted({tuple(s["selection"]) for s in steps}):
        motor, board = selection
        folder = workflow.demo(out / "fresh" / f"{motor}-{board}", cad, power=True, motor=motor, board=board)
        started = time.monotonic()
        asyncio.run(runner.run(folder))
        fresh[selection] = folder / "runs" / "001"
        print(f"  built {motor} with {board} in {time.monotonic() - started:.0f} s", flush=True)
    for item in steps:
        differs = compare(project / "runs" / item["run"], fresh[tuple(item["selection"])])
        item["differs"] = differs
        check(f"{item['step']} (run {item['run']}) equals a fresh build", not differs, ", ".join(differs))

    (out / "parity.json").write_text(json.dumps({"steps": steps, "checks": check.rows}, indent=2) + "\n")
    failed = [row for row in check.rows if not row["ok"]]
    print(f"{len(check.rows) - len(failed)} of {len(check.rows)} checks pass. See {out / 'parity.json'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
