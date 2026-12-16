"""Compare temporary macOS package sizes. Never install or distribute the probes."""
import argparse
import hashlib
import json
import platform
import plistlib
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path
from zipfile import BadZipFile, ZipFile

HOSTS = Path(__file__).resolve().parent / "desktop"


def payload_bytes(root):
    """Logical size of regular files, excluding symlinks to avoid counting targets twice."""
    return sum(p.stat().st_size for p in root.rglob("*") if not p.is_symlink() and p.is_file())


def stage_runtime(target, wheel):
    """Copy the same standalone interpreter and clean wheel environment for both clients."""
    base = Path(sys.base_prefix)
    packages = Path(sysconfig.get_path("purelib"))
    if (sys.prefix == sys.base_prefix or not (base / "BUILD").is_file()
            or not packages.is_relative_to(sys.prefix)):
        raise ValueError("Use a fresh virtual environment with a uv-managed standalone Python.")
    with ZipFile(wheel) as bundle:
        names = [name for name in bundle.namelist() if name.startswith("mango/") and not name.endswith("/")]
        if not names or any(".." in Path(name).parts or (packages / name).read_bytes() != bundle.read(name)
                            for name in names):
            raise ValueError("Installed Mango differs from the supplied wheel.")
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "direct_url.json")
    shutil.copytree(base / "bin", target / "bin", symlinks=True, ignore=ignore)
    shutil.copytree(base / "lib", target / "lib", symlinks=True,
                    ignore=shutil.ignore_patterns("site-packages", "__pycache__", "*.pyc"))
    shutil.copytree(packages, target / packages.relative_to(sys.prefix), symlinks=True, ignore=ignore)
    # Check imports in the staged location without writing caches or reading user packages.
    subprocess.run([target / "bin/python3", "-IB", "-c",
                    "import build123d, mango.studio, sys; from pathlib import Path; "
                    "assert Path(mango.studio.__file__).is_relative_to(sys.prefix)"], check=True)


def stage_client(engine, root):
    if engine == "chromium":
        path = subprocess.check_output(["node", "-p", "require('playwright').chromium.executablePath()"],
                                       text=True).strip()
        binary = Path(path)
        app = binary.parent.parent.parent
        if not binary.is_file() or app.suffix != ".app" or binary.parent != app / "Contents/MacOS":
            raise ValueError("Expected a local Chromium application bundle.")
        subprocess.run(["ditto", app, root / app.name], check=True)
        return binary.relative_to(app.parent)

    contents = root / "Mango Study.app/Contents"
    binary = contents / "MacOS/WebView"
    binary.parent.mkdir(parents=True)
    subprocess.run(["swiftc", "-O", HOSTS / "WebView.swift", "-o", binary], check=True)
    info = dict(CFBundleExecutable=binary.name, CFBundleIdentifier="local.mango.study",
                CFBundlePackageType="APPL", CFBundleVersion="1", NSHighResolutionCapable=True)
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))
    return binary.relative_to(root)


def measure(wheel):
    with tempfile.TemporaryDirectory(prefix="mango-size-") as directory:
        folder = Path(directory)
        root = folder / "payload"
        runtime = root / "runtime"
        stage_runtime(runtime, wheel)
        shared = payload_bytes(runtime)
        clients = {}
        for engine in ("webkit", "chromium"):
            binary = stage_client(engine, root)
            app = root / binary.parts[0]
            size = payload_bytes(app)
            package = folder / f"{engine}.pkg"
            subprocess.run(["pkgbuild", "--root", root, "--identifier", f"local.mango.study.{engine}",
                            "--version", "1", "--install-location", "/Applications/Mango Study", package],
                           stdout=subprocess.DEVNULL, check=True)
            files = subprocess.check_output(["pkgutil", "--payload-files", package], text=True)
            paths = {line.removeprefix("./") for line in files.splitlines()}
            if str(binary) not in paths or "runtime/bin/python3" not in paths:
                raise ValueError(f"Incomplete {engine} package.")
            clients[engine] = dict(clientBytes=size, payloadBytes=shared + size,
                                   installerBytes=package.stat().st_size)
            shutil.rmtree(app)
        return dict(macOS=platform.mac_ver()[0], machine=platform.machine(), python=platform.python_version(),
                    wheel=hashlib.sha256(wheel.read_bytes()).hexdigest(), runtimeBytes=shared, clients=clients)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", type=Path, required=True, help="wheel installed in a fresh study environment")
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("Package measurement requires macOS.")
    try:
        print(json.dumps(measure(args.wheel), indent=2))
    except (OSError, ValueError, BadZipFile, subprocess.SubprocessError) as error:
        print(f"Package study stopped. {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
