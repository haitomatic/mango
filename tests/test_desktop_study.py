"""Local desktop study checks. The test suite never opens native windows."""
import hashlib
import os
import sys
import tempfile
import unittest
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit
from zipfile import ZipFile

from test_web_studio import make_run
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
        args = SimpleNamespace(project=Path("."), engine="webkit", inspect=False, wheel=None)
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
