"""Run the same read-only Studio scene in local desktop prototypes."""
import argparse
import hashlib
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager, suppress
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from mango import runner, studio

HOSTS = Path(__file__).resolve().parent / "desktop"
ENGINES = ("webkit", "chromium")


def check_assets(wheel):
    """Reject mixed builds, including different renderers under the same Mango version."""
    assets = {"mango/web/" + name: studio.ASSETS / name for name, _ in studio.STATIC.values()}
    assets["mango/skill/scripts/raster.js"] = studio.SKILL / "scripts/raster.js"
    assets["mango/studio.py"] = Path(studio.__file__)
    with wheel.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
        stream.seek(0)
        with ZipFile(stream) as package:
            names = package.namelist()
            for name, path in assets.items():
                if names.count(name) != 1 or package.read(name) != path.read_bytes():
                    raise ValueError(f"Installed Studio differs from the supplied wheel at {name}")
    return digest


@contextmanager
def serve(project):
    httpd, url = studio.server(project)
    with httpd:
        thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        try:
            yield url
        finally:
            httpd.shutdown()
            thread.join()


def processes():
    """macOS reports RSS in KiB. Request executable names only, never arguments."""
    try:
        output = subprocess.check_output(["/bin/ps", "-axww", "-o", "pid=,ppid=,rss=,comm="], text=True,
                                         errors="replace", timeout=3)
    except subprocess.TimeoutExpired:
        raise ValueError("Could not sample client memory within three seconds.") from None
    rows = {}
    for line in output.splitlines():
        fields = line.split(None, 3)
        if len(fields) == 4:
            pid, parent, rss, executable = fields
            rows[int(pid)] = (int(parent), int(rss), executable)
    return rows


def client_rss(engine, launcher, before, rows):
    """One simultaneous snapshot. Ignore startup and shutdown with incomplete helpers."""
    if launcher not in rows:
        return None
    if engine == "webkit":
        # macOS starts these XPC services outside the AppKit host's process tree.
        members = {launcher}
        for role in ("WebContent", "Networking", "GPU"):
            matches = [pid for pid, (_, _, exe) in rows.items() if pid not in before
                       and "/WebKit.framework/" in exe and exe.endswith("/com.apple.WebKit." + role)]
            if len(matches) > 1:
                raise ValueError("Ambiguous WebKit helpers. Close other new web views and retry.")
            if not matches:
                return None
            members.add(matches[0])
    else:
        # The launcher is the development driver. Count the browser and its children.
        members = {pid for pid, (parent, _, _) in rows.items() if parent == launcher}
        while children := {pid for pid, (parent, _, _) in rows.items() if parent in members} - members:
            members.update(children)
        if not all(any(rows[pid][2].endswith(suffix) for pid in members)
                   for suffix in (" (Renderer)", " (GPU)")):
            return None
    return {"rssKiB": sum(rows[pid][1] for pid in members), "processes": len(members)}


def sample_memory(child, config, engine, before):
    deadline = time.monotonic() + 60
    peak = None
    samples = 0
    while True:
        try:
            output, diagnostics = child.communicate(config, timeout=0.1)
            break
        except subprocess.TimeoutExpired:
            if time.monotonic() >= deadline:
                raise
            config = None  # communicate resumes the first write after a timeout.
            sample = client_rss(engine, child.pid, before, processes())
            if sample:
                samples += 1
                if not peak or sample["rssKiB"] > peak["rssKiB"]:
                    peak = sample
    if not child.returncode and not peak:
        raise ValueError(f"Could not identify a complete {engine} client for memory sampling.")
    return output, diagnostics, {**peak, "samples": samples} if peak else None


def launch(command, url, inspect, scale, *, profile=False, memory_engine=None):
    # Keep the private session URL out of process arguments and diagnostics.
    config = json.dumps({"url": url, "width": 1120, "height": 700, "scale": scale,
                         "inspect": inspect, "profile": profile})
    if memory_engine:
        before = set(processes())
    started = time.time_ns() // 1_000_000
    with subprocess.Popen(command, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, start_new_session=True) as child:
        try:
            if memory_engine:
                output, diagnostics, peak = sample_memory(child, config, memory_engine, before)
            else:
                output, diagnostics = child.communicate(config, timeout=None if inspect else 60)
        except subprocess.TimeoutExpired:
            raise ValueError("Window did not respond within 60 seconds.") from None
        finally:
            if child.poll() is None:
                with suppress(ProcessLookupError):
                    os.killpg(child.pid, signal.SIGKILL)
        if child.returncode or not output:
            if "study-hidden" in diagnostics.splitlines():
                raise ValueError("Studio is hidden. Unlock the display and keep the window visible.")
            for stage in ("navigation", "loading", "review", "orbit", "reset", "focus", "summary", "content"):
                if f"study-{stage}" in diagnostics.splitlines():
                    raise ValueError(f"Desktop study stopped during {stage}.")
            raise ValueError("Window closed before the scene completed. Check the local runtime and project.")
    result = json.loads(output)
    if memory_engine:
        result["sampledPeak"] = peak
    if profile and not result.get("stageMs"):
        raise ValueError("This wheel does not support renderer profiling.")
    result["launchMs"] = result.pop("first") - started
    return result


def compare(candidate, results):
    problems = []
    for engine, result in results.items():
        if result["hidden"]:
            problems.append(f"{engine} was hidden during the study")
        if result["candidate"] != candidate:
            problems.append(f"{engine} opened a different candidate")
        if not result["focusRestored"]:
            problems.append(f"{engine} lost focus when closing Review")
        if min(result["coverage"], result["parts"], result["faces"]) <= 0:
            problems.append(f"{engine} showed an empty model")
    if len(results) == 2:
        left, right = results.values()
        for field in ("scale", "canvas", "parts", "faces", "coverage", "pixels"):
            if left[field] != right[field]:
                problems.append(f"Different {field} between windows")
    return problems


def study(args):
    digest = check_assets(args.wheel)
    project = args.project.resolve()
    snapshot = runner.snapshot(project)
    if not snapshot.candidate or snapshot.pending:
        raise ValueError("Choose a project with a completed reviewable version.")
    engines = [args.engine] if args.engine else ENGINES
    if args.chromium_first:
        engines = ENGINES[::-1]
    if args.memory and sys.platform != "darwin":
        raise ValueError("Client memory sampling requires macOS.")
    if "chromium" in engines:
        if not shutil.which("node"):
            raise ValueError("Install Node.js to run the Chromium prototype.")
        check = subprocess.run(["node", HOSTS / "chromium.cjs", "--check"], stderr=subprocess.DEVNULL)
        if check.returncode:
            raise ValueError("Install Playwright and its Chromium browser locally. See docs/DESKTOP.md.")
    results = {}
    with tempfile.TemporaryDirectory(prefix="mango-study-") as folder:
        native = Path(folder) / "WebView"
        if "webkit" in engines:
            if sys.platform != "darwin":
                raise ValueError("The WKWebView prototype requires macOS.")
            subprocess.run(["swiftc", "-O", HOSTS / "WebView.swift", "-o", native], check=True)
        commands = {"webkit": [native, HOSTS / "scene.js"], "chromium": ["node", HOSTS / "chromium.cjs"]}
        for engine in engines:
            print(f"Opening {engine}…", file=sys.stderr)
            # Match the screen where the native window actually opened.
            scale = results.get("webkit", {}).get("scale", args.chromium_first or 1)
            with serve(project) as url:
                results[engine] = launch(commands[engine], url, args.inspect, scale, profile=args.profile,
                                         memory_engine=engine if args.memory else None)
    if runner.snapshot(project).candidate != snapshot.candidate:
        raise ValueError("Project changed during the study.")
    mode = next((name for name in ("inspect", "memory", "profile") if getattr(args, name)), "timing")
    return {"system": platform.system(), "machine": platform.machine(), "wheel": digest,
            "mode": mode, "launchOrder": list(results),
            "candidate": snapshot.candidate, "windows": results,
            "issues": compare(snapshot.candidate, results)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("--wheel", type=Path, required=True, help="wheel installed in this environment")
    order = parser.add_mutually_exclusive_group()
    order.add_argument("--engine", choices=ENGINES, help="run one window instead of comparing both")
    order.add_argument("--chromium-first", type=int, choices=(1, 2), metavar="SCALE",
                       help="reverse the order using the Mac display scale (1 or 2)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--inspect", action="store_true", help="keep each window open until you close it")
    mode.add_argument("--profile", action="store_true", help="measure renderer stages separately")
    mode.add_argument("--memory", action="store_true", help="sample macOS client RSS during the run")
    args = parser.parse_args()
    if os.name != "posix":
        parser.error("This prototype currently requires a POSIX host.")
    try:
        report = study(args)
    except (OSError, ValueError, BadZipFile, subprocess.SubprocessError) as error:
        print(f"Study stopped. {error}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return int(bool(report["issues"]))


if __name__ == "__main__":
    sys.exit(main())
