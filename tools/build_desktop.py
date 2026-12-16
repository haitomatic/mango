"""Build a per-platform desktop Mango bundle with an isolated, offline CAD runtime."""

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"
MANIFEST_FORMAT = 1

if __package__:
    from . import smoke
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import smoke

BUNDLE_FORBIDDEN = re.compile(
    r"(^|/)(__pycache__|\.DS_Store|\.git|\.env(\.[^/]*)?)(/|$)"
    r"|\.py[co]$"
    r"|(^|/)(auth\.json|oauth_creds\.json|\.netrc|\.pypirc)$",
    re.IGNORECASE,
)


def platform_spec(system: str | None = None) -> dict:
    """Return the native Tauri bundle and runtime layout for the target operating system."""
    target = system or platform.system()
    specs = {
        "Darwin": {
            "bundles": "app",
            "bundle_rel": "target/release/bundle/macos/Mango.app",
            "runtime_rel": "Contents/Resources/runtime",
            "python_rel": "bin/python3",
            "binary_rel": "Contents/MacOS/mango-desktop",
            "kind": "macos-app",
        },
        "Linux": {
            "bundles": "deb",
            "bundle_rel": "target/release/bundle/deb",
            "runtime_rel": "runtime",
            "python_rel": "bin/python3",
            "binary_rel": "mango-desktop",
            "kind": "linux-deb",
        },
        "Windows": {
            "bundles": "nsis",
            "bundle_rel": "target/release/bundle/nsis",
            "runtime_rel": "runtime",
            "python_rel": "python.exe",
            "binary_rel": "mango-desktop.exe",
            "kind": "windows-nsis",
        },
    }
    if target not in specs:
        raise ValueError(f"Unsupported desktop target platform: {target}")
    return dict(specs[target])


def check_versions(root: Path = ROOT) -> str:
    """Require pyproject.toml, desktop/Cargo.toml and desktop/tauri.conf.json to agree."""
    py_ver = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    cargo_ver = tomllib.loads((root / "desktop/Cargo.toml").read_text(encoding="utf-8"))["package"]["version"]
    tauri_ver = json.loads((root / "desktop/tauri.conf.json").read_text(encoding="utf-8"))["version"]
    if len({py_ver, cargo_ver, tauri_ver}) != 1:
        raise ValueError(
            f"Version mismatch: pyproject.toml={py_ver}, Cargo.toml={cargo_ver}, tauri.conf.json={tauri_ver}"
        )
    return py_ver


def source_revision(root: Path = ROOT) -> dict:
    """Capture git revision and dirty state when building inside a checkout."""
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, check=True, timeout=5
        ).stdout.strip()
        dirty = bool(
            subprocess.run(
                ["git", "status", "--porcelain", "--untracked-files=no"],
                cwd=root, capture_output=True, text=True, check=True, timeout=5,
            ).stdout.strip()
        )
        return {"commit": commit, "dirty": dirty}
    except (OSError, subprocess.SubprocessError):
        return {"commit": None, "dirty": None}


def runtime_python(runtime: Path, *, system: str | None = None) -> Path:
    return runtime / platform_spec(system)["python_rel"]


def clean_bytecode(folder: Path) -> None:
    """Remove Python bytecode caches so bundled runtimes stay deterministic and clean."""
    for cache in list(folder.rglob("__pycache__")):
        if cache.is_dir() and not cache.is_symlink():
            shutil.rmtree(cache)
    for compiled in list(folder.rglob("*.pyc")) + list(folder.rglob("*.pyo")):
        if not compiled.is_symlink():
            compiled.unlink(missing_ok=True)


def stage_runtime(runtime: Path, wheel: Path, *, system: str | None = None) -> None:
    problems = smoke.inspect_wheel(wheel)
    if problems:
        raise ValueError(f"Release wheel failed inspection: {'; '.join(problems)}")
    target = system or platform.system()
    base = Path(sys.base_prefix)
    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    if version != "python3.12":
        raise ValueError("Run with a uv-managed standalone Python 3.12.")
    if target != "Windows" and not (base / "BUILD").is_file():
        raise ValueError("Run with a uv-managed standalone Python 3.12.")

    ignore = shutil.ignore_patterns("site-packages", "__pycache__", "*.pyc", "*.pyo")
    if target == "Windows":
        runtime.mkdir(parents=True)
        for name in ("python.exe", "python312.dll", "python3.dll"):
            src = base / name
            if src.is_file():
                shutil.copy2(src, runtime / name)
        for dll in base.glob("vcruntime*.dll"):
            shutil.copy2(dll, runtime / dll.name)
        for folder in ("Lib", "DLLs"):
            if (base / folder).is_dir():
                shutil.copytree(base / folder, runtime / folder, ignore=ignore)
        packages = runtime / "Lib" / "site-packages"
        packages.mkdir(parents=True, exist_ok=True)
    else:
        (runtime / "bin").mkdir(parents=True)
        shutil.copy2(base / "bin" / version, runtime / "bin/python3")
        stdlib = runtime / "lib" / version
        shutil.copytree(base / "lib" / version, stdlib, ignore=ignore)
        if target == "Darwin":
            shutil.copy2(base / "lib" / f"lib{version}.dylib", runtime / "lib")
        else:
            for shared in (base / "lib").glob(f"lib{version}.so*"):
                shutil.copy2(shared, runtime / "lib" / shared.name, follow_symlinks=False)
        packages = stdlib / "site-packages"

    requirements = runtime.parent / "requirements.txt"
    subprocess.run(
        ["uv", "export", "--offline", "--frozen", "--no-dev", "--no-emit-project", "--output-file", requirements],
        cwd=ROOT, stdout=subprocess.DEVNULL, check=True,
    )
    subprocess.run(
        ["uv", "pip", "install", "--offline", "--python", sys.executable, "--target", packages,
         "--link-mode", "copy", "--require-hashes", "-r", requirements],
        cwd=ROOT, check=True,
    )
    subprocess.run(
        ["uv", "pip", "install", "--offline", "--python", sys.executable, "--target", packages,
         "--link-mode", "copy", "--no-deps", wheel],
        cwd=ROOT, check=True,
    )
    # No shell entry points, bytecode caches or build-machine paths in the app resources.
    shutil.rmtree(packages / "bin", ignore_errors=True)
    shutil.rmtree(packages / "Scripts", ignore_errors=True)
    for origin in packages.glob("*.dist-info/direct_url.json"):
        origin.unlink()
    clean_bytecode(runtime)
    check_runtime(runtime, load_cad=False, system=target)


def check_runtime(runtime: Path, *, load_cad: bool = True, system: str | None = None) -> None:
    exe = runtime_python(runtime, system=system)
    subprocess.run(
        [exe, "-IB", "-c",
         "from mango import desktop, desktop_jobs, dimensions, motor_playback, providers; "
         "import sys; from pathlib import Path; from importlib.util import find_spec; "
         "assert all(Path(find_spec(m).origin).is_relative_to(sys.prefix) "
         "for m in ('mango', 'build123d', 'PIL')); "
         + ("import build123d, PIL.Image" if load_cad else "")],
        check=True, cwd=runtime, timeout=420,
    )


def bundle_inventory(bundle: Path) -> dict:
    """Hash every regular file in a bundle directory or installer archive deterministically."""
    bundle = Path(bundle)
    if bundle.is_symlink() or not bundle.exists():
        raise ValueError(f"Missing bundle at {bundle}")
    if bundle.is_file():
        digest = smoke.sha256(bundle)
        hashes = {bundle.name: digest}
        canonical = json.dumps(hashes, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return {
            "files": 1,
            "payload_bytes": bundle.stat().st_size,
            "manifest_sha256": hashlib.sha256(canonical).hexdigest(),
            "file_hashes": hashes,
            "forbidden": [],
        }

    hashes = {}
    payload_bytes = 0
    forbidden = []
    for root, dirs, files in os.walk(bundle, followlinks=False):
        dirs.sort()
        files.sort()
        root_path = Path(root)
        for name in files:
            path = root_path / name
            rel = path.relative_to(bundle).as_posix()
            if BUNDLE_FORBIDDEN.search(rel):
                forbidden.append(rel)
            if path.is_symlink():
                continue
            payload_bytes += path.stat().st_size
            hashes[rel] = smoke.sha256(path)
    canonical = json.dumps(hashes, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {
        "files": len(hashes),
        "payload_bytes": payload_bytes,
        "manifest_sha256": hashlib.sha256(canonical).hexdigest(),
        "file_hashes": hashes,
        "forbidden": sorted(forbidden),
    }


def inspect_signing(bundle: Path, *, system: str | None = None) -> dict:
    """Inspect real bundle code-signing and Gatekeeper status without fabricating trust."""
    target = system or platform.system()
    if target != "Darwin":
        return {"status": "unsigned", "authority": None, "notarized": False, "gatekeeper": "unavailable"}
    codesign = shutil.which("codesign")
    if not codesign:
        return {"status": "unknown", "authority": None, "notarized": False, "gatekeeper": "unavailable"}
    verify = subprocess.run(
        [codesign, "--verify", "--deep", "--strict", str(bundle)],
        capture_output=True, text=True, check=False, timeout=60,
    )
    if verify.returncode != 0:
        return {"status": "unsigned", "authority": None, "notarized": False, "gatekeeper": "rejected"}
    details = subprocess.run(
        [codesign, "-dvv", str(bundle)],
        capture_output=True, text=True, check=False, timeout=30,
    )
    text = details.stderr + "\n" + details.stdout
    authorities = [line.split("=", 1)[1].strip() for line in text.splitlines() if line.startswith("Authority=")]
    adhoc = "Signature=adhoc" in text or not authorities
    status = "ad-hoc" if adhoc else "signed"
    gatekeeper = "unavailable"
    notarized = False
    spctl = shutil.which("spctl")
    if spctl:
        assess = subprocess.run(
            [spctl, "--assess", "--type", "execute", "--verbose", str(bundle)],
            capture_output=True, text=True, check=False, timeout=30,
        )
        out = (assess.stdout + "\n" + assess.stderr).lower()
        gatekeeper = "accepted" if assess.returncode == 0 else "rejected"
        notarized = status == "signed" and gatekeeper == "accepted" and "notarized" in out
    return {
        "status": status,
        "authority": authorities[0] if authorities else None,
        "notarized": notarized,
        "gatekeeper": gatekeeper,
    }


def release_manifest(
    bundle: Path,
    *,
    wheel: Path,
    sdist: Path | None = None,
    version: str | None = None,
    system: str | None = None,
    cad_verified: bool = True,
) -> dict:
    """Create a verifiable manifest for a built desktop bundle."""
    target = system or platform.system()
    spec = platform_spec(target)
    inventory = bundle_inventory(bundle)
    if inventory["forbidden"]:
        raise ValueError(f"Bundle contains forbidden files: {', '.join(inventory['forbidden'][:10])}")
    return {
        "format_version": MANIFEST_FORMAT,
        "product": "Mango",
        "version": version or check_versions(),
        "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "source_revision": source_revision(),
        "platform": {
            "system": target,
            "release": platform.release(),
            "version": platform.version(),
            "machine": platform.machine(),
        },
        "wheel": {"name": wheel.name, "sha256": smoke.sha256(wheel)},
        "sdist": {"name": sdist.name, "sha256": smoke.sha256(sdist)} if sdist else None,
        "bundle": {
            "name": bundle.name,
            "kind": spec["kind"],
            "payload_bytes": inventory["payload_bytes"],
            "files": inventory["files"],
            "manifest_sha256": inventory["manifest_sha256"],
            "file_hashes": inventory["file_hashes"],
        },
        "signing": inspect_signing(bundle, system=target),
        "runtime": {
            "python": platform.python_version(),
            "isolated": True,
            "cad_verified": cad_verified,
        },
        "browser_fallback": "mango studio",
    }


def build(
    cli: list,
    *,
    wheel: Path | None = None,
    sdist: Path | None = None,
    bundles: str | None = None,
    out_manifest: Path | None = None,
) -> tuple[Path, dict]:
    version = check_versions()
    target_system = platform.system()
    spec = platform_spec(target_system)
    target = DESKTOP / "target"
    target.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="stage-", dir=target) as folder:
        stage = Path(folder)
        if wheel is None:
            subprocess.run(["uv", "build", "--offline", "--out-dir", stage], cwd=ROOT, check=True)
            wheel, = stage.glob("*.whl")
            sdist, = stage.glob("*.tar.gz")
            sdist_problems = smoke.inspect_sdist(sdist)
            if sdist_problems:
                raise ValueError(f"Source archive failed inspection: {'; '.join(sdist_problems)}")
        else:
            wheel = wheel.resolve(strict=True)
            if sdist is not None:
                sdist = sdist.resolve(strict=True)
        runtime = stage / "runtime"
        stage_runtime(runtime, wheel, system=target_system)
        resources = {runtime.relative_to(DESKTOP).as_posix() + "/": "runtime/"}
        config = json.dumps({"bundle": {"resources": resources}})
        bundle_kind = bundles or spec["bundles"]
        subprocess.run(
            [*cli, "build", "--bundles", bundle_kind, "--config", config, "--", "--locked", "--offline"],
            cwd=DESKTOP, check=True, env={**os.environ, "CARGO_NET_OFFLINE": "true"},
        )
        bundle = DESKTOP / spec["bundle_rel"]
        if bundle.is_dir() and target_system == "Darwin":
            check_runtime(bundle / spec["runtime_rel"], system=target_system)
        manifest = release_manifest(bundle, wheel=wheel, sdist=sdist, version=version, system=target_system)
    manifest_path = out_manifest or bundle.with_name(bundle.name + ".release.json")
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return bundle, manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tauri", type=Path, help="local Tauri 2 CLI executable (default cargo tauri)")
    parser.add_argument("--wheel", type=Path, help="existing release wheel to bundle instead of building one")
    parser.add_argument("--sdist", type=Path, help="matching source archive for the release manifest")
    parser.add_argument("--bundles", help="override Tauri bundle format (e.g. app, dmg, deb, nsis)")
    parser.add_argument("--out-manifest", type=Path, help="where to write the desktop release manifest JSON")
    args = parser.parse_args()
    bundle, manifest = build(
        [args.tauri.absolute()] if args.tauri else ["cargo", "tauri"],
        wheel=args.wheel,
        sdist=args.sdist,
        bundles=args.bundles,
        out_manifest=args.out_manifest,
    )
    print(f"{bundle}")
    print(f"version={manifest['version']} payload={manifest['bundle']['payload_bytes'] / (1024 * 1024):.2f} MiB "
          f"signing={manifest['signing']['status']} manifest={manifest['bundle']['manifest_sha256'][:12]}")


if __name__ == "__main__":
    main()
