"""Build the local macOS Studio app with an isolated, offline CAD runtime."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"


def stage_runtime(runtime, wheel):
    base = Path(sys.base_prefix)
    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    if not (base / "BUILD").is_file() or version != "python3.12":
        raise ValueError("Run with a uv-managed standalone Python 3.12.")
    (runtime / "bin").mkdir(parents=True)
    shutil.copy2(base / "bin" / version, runtime / "bin/python3")
    stdlib = runtime / "lib" / version
    shutil.copytree(base / "lib" / version, stdlib,
                    ignore=shutil.ignore_patterns("site-packages", "__pycache__", "*.pyc"))
    shutil.copy2(base / "lib" / f"lib{version}.dylib", runtime / "lib")
    packages = stdlib / "site-packages"
    requirements = runtime.parent / "requirements.txt"
    subprocess.run(["uv", "export", "--offline", "--frozen", "--no-dev", "--no-emit-project",
                    "--output-file", requirements], cwd=ROOT, stdout=subprocess.DEVNULL, check=True)
    subprocess.run(["uv", "pip", "install", "--offline", "--python", sys.executable, "--target", packages,
                    "--link-mode", "copy", "--require-hashes", "-r", requirements],
                   cwd=ROOT, check=True)
    subprocess.run(["uv", "pip", "install", "--offline", "--python", sys.executable, "--target", packages,
                    "--link-mode", "copy", "--no-deps", wheel], cwd=ROOT, check=True)
    # No shell entry points or build-machine paths in the app resources.
    shutil.rmtree(packages / "bin", ignore_errors=True)
    for origin in packages.glob("*.dist-info/direct_url.json"):
        origin.unlink()
    check_runtime(runtime, load_cad=False)


def check_runtime(runtime, *, load_cad=True):
    subprocess.run([runtime / "bin/python3", "-IB", "-c",
                    "from mango import desktop, dimensions, motor_playback; "
                    "import sys; from pathlib import Path; from importlib.util import find_spec; "
                    "assert all(Path(find_spec(m).origin).is_relative_to(sys.prefix) "
                    "for m in ('mango', 'build123d', 'PIL')); "
                    + ("import build123d, PIL.Image" if load_cad else "")],
                   check=True, cwd=runtime, timeout=420)


def build(cli):
    target = DESKTOP / "target"
    target.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="stage-", dir=target) as folder:
        stage = Path(folder)
        subprocess.run(["uv", "build", "--offline", "--wheel", "--out-dir", stage], cwd=ROOT, check=True)
        wheel, = stage.glob("*.whl")
        runtime = stage / "runtime"
        stage_runtime(runtime, wheel)
        resources = {runtime.relative_to(DESKTOP).as_posix() + "/": "runtime/"}
        config = json.dumps({"bundle": {"resources": resources}})
        subprocess.run([*cli, "build", "--bundles", "app", "--config", config, "--", "--locked", "--offline"],
                       cwd=DESKTOP, check=True, env={**os.environ, "CARGO_NET_OFFLINE": "true"})
    app = target / "release/bundle/macos/Mango.app"
    check_runtime(app / "Contents/Resources/runtime")
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tauri", type=Path, help="local Tauri 2 CLI executable (default cargo tauri)")
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("This local bundle recipe requires macOS.")
    print(build([args.tauri.absolute()] if args.tauri else ["cargo", "tauri"]))


if __name__ == "__main__":
    main()
