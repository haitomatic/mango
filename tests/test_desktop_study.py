"""Local desktop study checks. The test suite never opens native windows."""
import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import urlsplit
from zipfile import ZipFile

from test_web_studio import make_run
from tools import desktop_packages as packages
from tools import desktop_study as study


class DesktopStudyTests(unittest.TestCase):
    def test_scene_has_no_job_access_and_server_closes_after_failure(self):
        project = Path(self.enterContext(tempfile.TemporaryDirectory()))
        make_run(project, "001")
        with self.assertRaisesRegex(ValueError, "aborted"):
            with study.serve(project) as url:
                service = urlsplit(url)
                for method, route, status in (("GET", "latest/summary", 200), ("GET", "jobs/session", 404),
                                              ("POST", "jobs", 404)):
                    conn = HTTPConnection(service.hostname, service.port, timeout=2)
                    try:
                        conn.request(method, service.path + route, headers={"Origin": "http://" + service.netloc})
                        response = conn.getresponse()
                        response.read()
                        self.assertEqual(response.status, status)
                    finally:
                        conn.close()
                raise ValueError("aborted")
        with self.assertRaises(OSError):
            HTTPConnection(service.hostname, service.port, timeout=2).connect()

    def test_identical_pixels_need_the_same_scene_and_working_keyboard(self):
        result = dict(candidate="001-a", scale=2, canvas=[800, 600], parts=2, faces=20,
                      coverage=400, focusRestored=True, pixels="same", hidden=False)
        windows = {"webkit": result, "chromium": result.copy()}
        self.assertEqual(study.compare("001-a", windows), [])
        for field, value in (("candidate", "002-b"), ("focusRestored", False), ("coverage", 0), ("hidden", True),
                             ("pixels", "other"), ("faces", 1), ("scale", 1), ("canvas", [400, 300])):
            with self.subTest(field=field):
                windows["chromium"] = {**result, field: value}
                self.assertTrue(study.compare("001-a", windows))
        self.assertTrue(study.compare("001-a", {"webkit": {**result, "coverage": 0}}))

    def test_changed_renderer_rejected_before_launch(self):
        wheel = Path(self.enterContext(tempfile.TemporaryDirectory())) / "studio.whl"
        for changed in (False, True):
            with ZipFile(wheel, "w") as bundle:
                for name, _ in study.studio.STATIC.values():
                    bundle.write(study.studio.ASSETS / name, "mango/web/" + name)
                bundle.write(study.studio.__file__, "mango/studio.py")
                renderer = (study.studio.SKILL / "scripts/raster.js").read_bytes()
                bundle.writestr("mango/skill/scripts/raster.js", renderer + (b" " if changed else b""))
            if changed:
                with self.assertRaisesRegex(ValueError, "raster.js"):
                    study.check_assets(wheel)
            else:
                self.assertEqual(study.check_assets(wheel), hashlib.sha256(wheel.read_bytes()).hexdigest())

    def test_pending_and_changed_projects_cannot_supply_a_comparison(self):
        args = SimpleNamespace(project=Path("."), engine="webkit", inspect=False, wheel=None,
                               memory=False, profile=False, chromium_first=None)
        self.enterContext(patch.object(study, "check_assets", return_value="hash"))
        self.enterContext(patch.object(study.sys, "platform", "darwin"))
        self.enterContext(patch.object(study.subprocess, "run"))
        serve = self.enterContext(patch.object(study, "serve"))
        launch = self.enterContext(patch.object(study, "launch"))
        snapshot = self.enterContext(patch.object(study.runner, "snapshot"))
        snapshot.return_value = SimpleNamespace(candidate="001-a", pending="build")
        with self.assertRaisesRegex(ValueError, "reviewable"):
            study.study(args)
        launch.assert_not_called()
        snapshot.side_effect = [SimpleNamespace(candidate="001-a", pending=""),
                                SimpleNamespace(candidate="002-b", pending="")]
        with self.assertRaisesRegex(ValueError, "changed"):
            study.study(args)
        serve.return_value.__exit__.assert_called_once()

    def test_reversed_study_checks_requested_scale_against_actual_display(self):
        args = SimpleNamespace(project=Path("."), engine=None, inspect=False, wheel=None,
                               memory=True, profile=False, chromium_first=2)
        self.enterContext(patch.object(study, "check_assets", return_value="hash"))
        self.enterContext(patch.object(study.sys, "platform", "darwin"))
        self.enterContext(patch.object(study.shutil, "which", return_value="node"))
        self.enterContext(patch.object(study.subprocess, "run", return_value=SimpleNamespace(returncode=0)))
        self.enterContext(patch.object(study, "serve"))
        snapshot = SimpleNamespace(candidate="001-a", pending="")
        self.enterContext(patch.object(study.runner, "snapshot", return_value=snapshot))
        scene = dict(candidate="001-a", canvas=[800, 600], parts=2, faces=20,
                     coverage=400, focusRestored=True, pixels="same", hidden=False)
        launch = self.enterContext(patch.object(study, "launch", side_effect=[dict(scene, scale=scale)
                                                                               for scale in (2, 1)]))
        report = study.study(args)
        self.assertEqual(report["launchOrder"], ["chromium", "webkit"])
        self.assertEqual(report["mode"], "memory")
        self.assertEqual(launch.call_args_list[0].args[3], 2)
        self.assertEqual(launch.call_args_list[0].kwargs["memory_engine"], "chromium")
        self.assertEqual(report["issues"], ["Different scale between windows"])

    def test_webkit_counts_only_new_helpers_and_rejects_ambiguous_samples(self):
        prefix = "/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit."
        rows = {4: (1, 500, prefix + "GPU"), 5: (1, 10, "WebView"),
                6: (1, 20, prefix + "WebContent"), 7: (1, 30, prefix + "GPU")}
        self.assertIsNone(study.client_rss("webkit", 5, {4}, rows))
        rows[8] = (1, 40, prefix + "Networking")
        self.assertEqual(study.client_rss("webkit", 5, {4}, rows), {"rssKiB": 100, "processes": 4})
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            study.client_rss("webkit", 5, set(), rows)

    def test_memory_peak_is_simultaneous_and_excludes_driver_and_other_windows(self):
        rows = {1: (0, 1000, "node"), 2: (1, 100, "Browser"), 3: (2, 10, "Helper (GPU)"),
                4: (2, 5, "Other"), 5: (4, 10, "Helper (Renderer)"), 6: (0, 900, "Helper (Renderer)")}
        self.assertIsNone(study.client_rss("chromium", 1, set(), {k: v for k, v in rows.items() if k != 5}))
        later = {**rows, 2: (1, 10, "Browser"), 5: (4, 130, "Helper (Renderer)")}
        child = Mock(pid=1, returncode=0)
        timeout = subprocess.TimeoutExpired("client", 0.1)
        child.communicate.side_effect = [timeout, timeout, ("result", "")]
        with patch.object(study, "processes", side_effect=[rows, later]):
            _, _, peak = study.sample_memory(child, "session", "chromium", set())
        self.assertEqual(peak, {"rssKiB": 155, "processes": 4, "samples": 2})
        self.assertEqual([call.args[0] for call in child.communicate.call_args_list], ["session", None, None])

    def test_package_size_excludes_symlinks_and_keeps_common_runtime(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "runtime").mkdir()
        (root / "runtime/python3").write_bytes(b"python")
        (root / "client").write_bytes(b"host")
        if os.name == "posix":
            (root / "runtime/python").symlink_to("python3")
        self.assertEqual(packages.payload_bytes(root), 10)

    @unittest.skipUnless(os.name == "posix", "local prototype uses process groups")
    def test_private_url_passed_only_on_stdin_and_redacted_on_failure(self):
        url = "http://127.0.0.1:1234/private-test-session/"
        probe = """import json, sys, time
config = json.load(sys.stdin)
assert config["url"] not in sys.argv
assert config["scale"] == 2
print(json.dumps({"first": time.time_ns() // 1000000}))
"""
        result = study.launch([sys.executable, "-c", probe], url, False, 2)
        self.assertGreaterEqual(result["launchMs"], 0)
        fail = "import sys; print(sys.stdin.read(), file=sys.stderr); sys.exit(1)"
        with self.assertRaises(ValueError) as caught:
            study.launch([sys.executable, "-c", fail], url, False, 1)
        self.assertNotIn(url, str(caught.exception))
        hidden = "import sys; print('study-hidden', file=sys.stderr); sys.exit(1)"
        with self.assertRaisesRegex(ValueError, "keep the window visible"):
            study.launch([sys.executable, "-c", hidden], url, False, 1)
