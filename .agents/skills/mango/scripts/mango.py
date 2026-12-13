# /// script
# requires-python = ">=3.11,<3.14"
# dependencies = ["build123d==0.11.1"]
# ///
"""Build, inspect and approve local robot design candidates for the Mango skill."""

import argparse
import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
import textwrap
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from plan import require, validate

SCRIPTS = Path(__file__).resolve().parent
SOURCES = ("intent.txt", "plan.json", "model.py", "guide.md")


def say(label, detail):
    field = f"{label:<10}"
    if sys.stdout.isatty():
        if "NO_COLOR" not in os.environ:
            colors = {"pass": 35, "fail": 203, "Stopped": 203, "manual": 109}
            field = f"\033[1;38;5;{colors.get(label, 214)}m{field}\033[0m"
        if label in ("pass", "fail", "manual"):
            width = max(32, shutil.get_terminal_size().columns - 14)
            detail = ("\n" + " " * 13).join(textwrap.wrap(detail, width, break_long_words=False))
    print(f"  {field} {detail}", flush=True)


def dump(path, value):
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def files(folder):
    for path in sorted(folder.iterdir()):
        if path.name in (".DS_Store", "__pycache__"):
            continue
        require(not path.is_symlink(), f"Use a local copy instead of symlink {path}")
        if path.is_dir():
            yield from files(path)
        else:
            require(path.is_file(), f"Expected a regular file at {path}")
            yield path


def inputs(project):
    for name in SOURCES:
        path = project / name
        require(
            path.is_file() and not path.is_symlink() and path.stat().st_size,
            f"Missing or empty design file: {path}",
        )
        yield path
    extras = project / "extras"
    require(not extras.is_symlink(), "extras must be a local directory")
    if extras.exists():
        yield from files(extras)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def manifest(root, paths):
    return {p.relative_to(root).as_posix(): digest(p.read_bytes()) for p in paths}


def latest(project):
    runs = project / "runs"
    require(not runs.is_symlink(), "Use a local runs folder")
    if not runs.exists():
        return 0
    return max((int(p.name) for p in runs.iterdir() if p.name.isdecimal()), default=0)


def review(run, plan, report):
    with (run / "BOM.csv").open("w", encoding="utf-8", newline="") as out:
        writer = csv.writer(out)
        fields = ("id", "name", "material", "process")
        writer.writerow(fields)
        for part in plan["parts"]:
            writer.writerow([part[k] for k in fields])

    lines = [
        f"# {plan['name']} · Run {run.name}",
        "",
        "**Ready for design review**" if report["status"] == "review" else "**Repair needed**",
        "",
        (
            "[Explore in 3D](preview.html) · [STEP](assembly.step) · [Parts](BOM.csv) · "
            "[Build guide](source/guide.md) · [Original prompt](source/intent.txt)"
        ),
        "",
        "Automatic checks cover the modeled pose. Manual checks remain open, even after design approval.",
        "",
        "## Verification",
        "",
    ]
    for row in report["checks"]:
        key = row.get("requirement", "CAD")
        lines.append(f"- **{row['status'].upper()}** · {key} / {row['id']} — {row['detail']}")
    meshes = sorted((run / "print").glob("*.stl"))
    if meshes:
        lines.extend(
            [
                "",
                "## Parts to slice",
                "",
                "Each file sits at Z = 0 in its planned orientation. Inspect the layers before printing.",
                "",
            ]
        )
        lines.extend(f"- [{p.name}](print/{p.name})" for p in meshes)
    for title, items in [
        ("Requirements", [f"{r['id']} · {r['text']}" for r in plan["requirements"]]),
        ("Assumptions", plan["assumptions"]),
        ("Interfaces", plan["interfaces"]),
    ]:
        if items:
            lines.extend(["", f"## {title}", "", *(f"- {item}" for item in items)])
    (run / "review.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def build(project):
    project = project.resolve()
    run = project / "runs" / f"{latest(project) + 1:03d}"
    source = run / "source"
    run.mkdir(parents=True)
    say("MANGO", f"{project.name}  /  run {run.name}")
    try:
        for path in inputs(project):
            target = source / path.relative_to(project)
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(path, target)
        plan = load(source / "plan.json")
        validate(plan)
        say(
            "Plan",
            f"{plan['name']}  ·  {len(plan['requirements'])} requirements  ·  "
            f"{len(plan['parts'])} parts",
        )
        before = manifest(source, files(source))
        step = run / "assembly.step"
        say("Build", "Generating assembly.step")
        subprocess.run(
            [sys.executable, "-B", SCRIPTS / "synthesize.py", step], cwd=source, check=True, timeout=180
        )
        require(before == manifest(source, files(source)), "Model modified its inputs")
        say("Verify", "Reading back STEP and checking the assembly")
        from preview import write_preview
        from verify import export_meshes, verify

        parts, checks = verify(step, plan)
        for row in sorted(checks, key=lambda row: row["status"] == "manual"):
            say(row["status"], f"{row['id']}  ·  {row['detail']}")
        counts = Counter(row["status"] for row in checks)
        failed = counts["fail"] > 0
        say(
            "Checks",
            f"{counts['pass']} passed  ·  {counts['fail']} failed  ·  {counts['manual']} manual",
        )
        report = {"status": "failed" if failed else "review", "checks": checks}
        write_preview(
            run / "preview.html", plan["name"], parts, {p["id"]: p["name"] for p in plan["parts"]}
        )
        if not failed:
            export_meshes(parts, plan, run / "print")
        review(run, plan, report)
        dump(run / "report.json", report)
        if not failed:
            dump(run / "manifest.json", manifest(run, files(run)))
    except Exception as exc:
        dump(run / "report.json", {"status": "failed", "error": str(exc)})
        raise
    say("Review", run / "review.md")
    say("3D view", run / "preview.html")
    if failed:
        say("Repair", "Fix the failed checks in the project and build again.")
        return 1
    say("Candidate", token(run))
    return 0


def token(run):
    return run.name + "-" + digest((run / "manifest.json").read_bytes())[:12]


def inspect_candidate(project):
    number = latest(project)
    require(number, "Build a candidate first")
    run = project / "runs" / f"{number:03d}"
    require(not run.is_symlink(), "Expected a local run directory")
    require((run / "report.json").exists(), f"Run {run.name} incomplete. Rebuild.")
    report = load(run / "report.json")
    require(report.get("status") == "review", f"Run {run.name} failed. See {run / 'report.json'}")
    listing = run / "manifest.json"
    expected = load(listing)
    require(
        expected == manifest(run, (p for p in files(run) if p != listing)),
        "Candidate contents changed. Rebuild before approval.",
    )
    require(
        manifest(project, inputs(project)) == manifest(run / "source", files(run / "source")),
        "Design changed. Rebuild before approval.",
    )
    return run


def approve(project, candidate):
    run = inspect_candidate(project)
    listing = (run / "manifest.json").read_bytes()
    require(
        candidate == run.name + "-" + digest(listing)[:12],
        "Use the exact candidate ID from the latest review",
    )
    releases = project / "releases"
    require(not releases.is_symlink(), "Use a local releases folder")
    releases.mkdir(exist_ok=True)
    archive = releases / f"v{run.name}.zip"
    receipt = {
        "candidate": candidate,
        "approved_at": datetime.now(UTC).isoformat(),
        "scope": "Design review only. Manual checks remain open.",
    }
    with TemporaryDirectory(dir=releases) as staging:
        staged = Path(staging) / archive.name
        with ZipFile(staged, "x", compression=ZIP_DEFLATED) as out:
            for name, expected in json.loads(listing).items():
                data = (run / name).read_bytes()
                require(digest(data) == expected, f"{name} changed during approval")
                out.writestr(name, data)
            out.writestr("manifest.json", listing)
            out.writestr("approval.json", json.dumps(receipt, indent=2))
        require(candidate == token(inspect_candidate(project)), "Candidate changed during approval")
        os.link(staged, archive)  # Publish the complete ZIP without replacing an earlier approval.
    say("Approved", archive)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for name, help_text in [
        ("build", "run trusted model.py and check a new design candidate"),
        ("status", "check whether the latest candidate still matches the project"),
        ("approve", "archive a specific design after explicit human approval"),
    ]:
        action = actions.add_parser(name, help=help_text)
        action.add_argument("project", type=Path)
        if name == "approve":
            action.add_argument("candidate", help="ID printed at review, including its hash")
    args = parser.parse_args()
    project = args.project.resolve()
    try:
        require(project.is_dir(), f"No such project: {project}")
        if args.action == "build":
            return build(project)
        if args.action == "approve":
            approve(project, args.candidate)
        else:
            run = inspect_candidate(project)
            say("Candidate", token(run))
            say("Review", run / "review.md")
            say("3D view", run / "preview.html")
            archive = project / "releases" / f"v{run.name}.zip"
            if archive.exists():
                say("Approved", archive)
        return 0
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        RuntimeError,
        ImportError,
        subprocess.SubprocessError,
    ) as exc:
        say("Stopped", str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
