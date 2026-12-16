"""Test desktop release packaging, signing inspection, atomic upgrade/rollback and qualification."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tools import build_desktop, desktop_release


def make_bundle(folder: Path, *, name: str = "Mango.app", version: str = "0.3.0", extra: dict | None = None):
    """Build a lightweight synthetic bundle and release manifest for lifecycle testing."""
    bundle = folder / name
    files = {
        "Contents/Info.plist": f"<plist>{version}</plist>\n",
        "Contents/MacOS/mango-desktop": f"binary-{version}\n",
        "Contents/Resources/runtime/bin/python3": f"python-{version}\n",
        **(extra or {}),
    }
    for rel, content in files.items():
        path = bundle / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    wheel = folder / f"mango_robotics-{version}-py3-none-any.whl"
    wheel.write_bytes(f"wheel-{version}".encode("utf-8"))
    with patch.object(build_desktop, "inspect_signing", return_value={
        "status": "ad-hoc", "authority": None, "notarized": False, "gatekeeper": "rejected",
    }):
        manifest = build_desktop.release_manifest(bundle, wheel=wheel, version=version, system="Darwin")
    return bundle, manifest


def make_report(system: str, wheel_sha: str, *, outcome: str = "pass", signing: dict | None = None):
    return {
        "format_version": desktop_release.REPORT_FORMAT,
        "outcome": outcome,
        "version": "0.3.0",
        "host": {"system": system, "release": "1.0", "machine": "arm64", "python": "3.12.8"},
        "wheel": {"name": "mango_robotics-0.3.0-py3-none-any.whl", "sha256": wheel_sha},
        "signing": signing or {"status": "signed", "authority": "Developer ID", "notarized": True},
        "project_parity": {
            "candidate": "001-abcdef012345",
            "manifest_sha256": "a" * 64,
            "archive_sha256": "b" * 64,
            "matched": outcome == "pass",
        },
        "steps": [{"step": name, "ok": outcome == "pass", "seconds": 0.1, "detail": ""} for name in desktop_release.REQUIRED_STEPS],
    }


class DesktopReleaseTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_versions_and_platform_specs_are_consistent(self):
        if (build_desktop.ROOT / "desktop/Cargo.toml").is_file():
            version = build_desktop.check_versions()
            self.assertRegex(version, r"^\d+\.\d+\.\d+")
        for system, exe in (("Darwin", "bin/python3"), ("Linux", "bin/python3"), ("Windows", "python.exe")):
            spec = build_desktop.platform_spec(system)
            self.assertEqual(spec["python_rel"], exe)
        with self.assertRaises(ValueError):
            build_desktop.platform_spec("Plan9")

        fake = self.root / "repo"
        (fake / "desktop").mkdir(parents=True)
        (fake / "pyproject.toml").write_text('[project]\nversion = "0.3.0"\n', encoding="utf-8")
        (fake / "desktop/Cargo.toml").write_text('[package]\nversion = "0.3.0"\n', encoding="utf-8")
        (fake / "desktop/tauri.conf.json").write_text('{"version": "0.3.0"}\n', encoding="utf-8")
        self.assertEqual(build_desktop.check_versions(fake), "0.3.0")
        (fake / "desktop/Cargo.toml").write_text('[package]\nversion = "0.3.1"\n', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Version mismatch"):
            build_desktop.check_versions(fake)

    def test_inventory_and_verification_catch_tampering_and_bytecode(self):
        bundle, manifest = make_bundle(self.root / "src")
        self.assertEqual(desktop_release.verify_bundle(bundle, manifest), [])

        # Modify a file -> detected immediately.
        binary = bundle / "Contents/MacOS/mango-desktop"
        original = binary.read_bytes()
        binary.write_bytes(original + b"tamper")
        problems = desktop_release.verify_bundle(bundle, manifest)
        self.assertTrue(any("changed files" in p for p in problems), problems)
        binary.write_bytes(original)

        # Stray bytecode inside the app bundle -> rejected.
        pyc = bundle / "Contents/Resources/runtime/__pycache__/bad.pyc"
        pyc.parent.mkdir(parents=True)
        pyc.write_bytes(b"bytecode")
        problems = desktop_release.verify_bundle(bundle, manifest)
        self.assertTrue(any("forbidden files" in p for p in problems), problems)

    def test_signing_inspection_distinguishes_signed_adhoc_and_unsigned(self):
        bundle = self.root / "Mango.app"
        bundle.mkdir()
        self.assertEqual(build_desktop.inspect_signing(bundle, system="Linux")["status"], "unsigned")
        self.assertEqual(build_desktop.inspect_signing(bundle, system="Windows")["status"], "unsigned")

        with patch.object(build_desktop.shutil, "which", side_effect=lambda name: f"/usr/bin/{name}"):
            with patch.object(build_desktop.subprocess, "run", side_effect=[
                SimpleNamespace(returncode=1, stdout="", stderr="not signed"),
            ]):
                self.assertEqual(build_desktop.inspect_signing(bundle, system="Darwin")["status"], "unsigned")

            with patch.object(build_desktop.subprocess, "run", side_effect=[
                SimpleNamespace(returncode=0, stdout="", stderr=""),
                SimpleNamespace(returncode=0, stdout="", stderr="Signature=adhoc\n"),
                SimpleNamespace(returncode=3, stdout="", stderr="rejected"),
            ]):
                adhoc = build_desktop.inspect_signing(bundle, system="Darwin")
                self.assertEqual(adhoc["status"], "ad-hoc")
                self.assertFalse(adhoc["notarized"])

            with patch.object(build_desktop.subprocess, "run", side_effect=[
                SimpleNamespace(returncode=0, stdout="", stderr=""),
                SimpleNamespace(returncode=0, stdout="", stderr="Authority=Developer ID Application: Mango\n"),
                SimpleNamespace(returncode=0, stdout="accepted\nsource=Notarized Developer ID\n", stderr=""),
            ]):
                signed = build_desktop.inspect_signing(bundle, system="Darwin")
                self.assertEqual(signed["status"], "signed")
                self.assertEqual(signed["authority"], "Developer ID Application: Mango")
                self.assertTrue(signed["notarized"])

    def test_install_upgrade_failed_updates_rollback_and_uninstall_preserve_projects(self):
        v1_bundle, v1_manifest = make_bundle(self.root / "v1", version="0.3.0")
        v2_bundle, v2_manifest = make_bundle(
            self.root / "v2", version="0.3.1", extra={"Contents/Resources/release.txt": "v2\n"}
        )
        v3_bundle, v3_manifest = make_bundle(
            self.root / "v3", version="0.3.2", extra={"Contents/Resources/release.txt": "v3\n"}
        )
        apps = self.root / "Applications"
        user_project = self.root / "Projects" / "my-rover"
        user_project.mkdir(parents=True)
        saved_archive = user_project / "v001.zip"
        saved_archive.write_bytes(b"approved-zip-bytes")

        # Clean install v1.
        installed = desktop_release.install_bundle(v1_bundle, v1_manifest, apps)
        self.assertEqual(installed["status"], "installed")
        active = apps / "Mango.app"
        self.assertEqual(desktop_release.verify_bundle(active, v1_manifest), [])

        # Duplicate install fails cleanly without overwriting.
        with self.assertRaises(desktop_release.ReleaseError):
            desktop_release.install_bundle(v1_bundle, v1_manifest, apps)

        # Upgrade v1 -> v2.
        upgraded = desktop_release.upgrade_bundle(apps, v2_bundle, v2_manifest)
        self.assertEqual(upgraded["status"], "upgraded")
        self.assertEqual(desktop_release.verify_bundle(active, v2_manifest), [])

        # Tampered update rejected BEFORE touching active v2.
        tampered_dir = self.root / "tampered"
        tampered_bundle, _ = make_bundle(
            tampered_dir, version="0.3.2", extra={"Contents/Resources/release.txt": "tampered\n"}
        )
        with self.assertRaises(desktop_release.UpdateRejected):
            desktop_release.upgrade_bundle(apps, tampered_bundle, v3_manifest)
        self.assertEqual(desktop_release.verify_bundle(active, v2_manifest), [])

        # Simulated post-swap health failure triggers automatic rollback to v2.
        def broken_startup(_path: Path):
            raise RuntimeError("startup crash")

        failed = desktop_release.upgrade_bundle(apps, v3_bundle, v3_manifest, check_installed=broken_startup)
        self.assertEqual(failed["status"], "rolled_back")
        self.assertEqual(failed["active"]["manifest_sha256"], v2_manifest["bundle"]["manifest_sha256"])
        self.assertEqual(desktop_release.verify_bundle(active, v2_manifest), [])
        receipt = json.loads((apps / desktop_release.RECEIPT).read_text(encoding="utf-8"))
        self.assertEqual(len(receipt["failed_updates"]), 1)
        self.assertTrue(receipt["failed_updates"][0]["rolled_back"])

        # Explicit rollback restores v1 byte-for-byte.
        rolled = desktop_release.rollback_bundle(apps)
        self.assertEqual(rolled["status"], "rolled_back")
        self.assertEqual(rolled["active"]["manifest_sha256"], v1_manifest["bundle"]["manifest_sha256"])
        self.assertEqual(desktop_release.verify_bundle(active, v1_manifest), [])

        # Uninstall removes app and receipt while preserving external user projects.
        removed = desktop_release.uninstall_bundle(apps)
        self.assertEqual(removed["status"], "uninstalled")
        self.assertFalse(active.exists())
        self.assertFalse((apps / desktop_release.RECEIPT).exists())
        self.assertEqual(saved_archive.read_bytes(), b"approved-zip-bytes")

    def test_qualify_desktop_marks_untested_platforms_and_enforces_signing_gate(self):
        wheel_sha = "c" * 64
        mac = make_report("Darwin", wheel_sha, signing={"status": "ad-hoc", "authority": None, "notarized": False})
        linux = make_report("Linux", wheel_sha, signing={"status": "signed", "authority": "GPG", "notarized": False})
        windows = make_report("Windows", wheel_sha, signing={"status": "signed", "authority": "Authenticode", "notarized": False})

        partial = desktop_release.qualify_desktop([mac], wheel_sha256=wheel_sha)
        self.assertEqual(partial["status"], "blocked")
        self.assertEqual(partial["untested_platforms"], ["Linux", "Windows"])
        self.assertEqual(partial["platform_matrix"], {"Darwin": "passed", "Linux": "untested", "Windows": "untested"})

        unsigned_all = desktop_release.qualify_desktop([mac, linux, windows], wheel_sha256=wheel_sha, require_signed=True)
        self.assertEqual(unsigned_all["status"], "blocked")
        self.assertTrue(any("ad-hoc" in b for b in unsigned_all["blockers"]), unsigned_all["blockers"])
        self.assertTrue(any("notarized" in b for b in unsigned_all["blockers"]), unsigned_all["blockers"])

        signed_mac = make_report("Darwin", wheel_sha)
        ready = desktop_release.qualify_desktop([signed_mac, linux, windows], wheel_sha256=wheel_sha, require_signed=True)
        self.assertEqual(ready["status"], "ready")
        self.assertEqual(ready["untested_platforms"], [])
        self.assertEqual(ready["blockers"], [])

        wrong_wheel = desktop_release.qualify_desktop([signed_mac, linux, windows], wheel_sha256="d" * 64)
        self.assertEqual(wrong_wheel["status"], "blocked")
        self.assertTrue(any("different wheel" in b for b in wrong_wheel["blockers"]))


if __name__ == "__main__":
    unittest.main()
