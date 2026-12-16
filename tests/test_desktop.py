"""Exercise the isolated desktop child over its actual pipes and loopback socket."""

import json
import subprocess
import sys
import tempfile
import unittest
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlsplit

from mango.desktop import project_root
from test_web_studio import make_run


class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.project = self.root / "Mángo project"
        self.candidate = make_run(self.project, "001")

    def start(self, selection):
        child = subprocess.Popen(
            [sys.executable, "-IB", "-m", "mango.desktop"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=self.root,
        )
        self.addCleanup(self.cleanup_child, child)
        child.stdin.write(json.dumps(str(selection)).encode() + b"\n")
        child.stdin.flush()
        return child

    @staticmethod
    def cleanup_child(child):
        if child.poll() is None:
            child.kill()
        child.wait(timeout=5)
        for pipe in (child.stdin, child.stdout, child.stderr):
            pipe.close()

    @staticmethod
    def request(url, route, *, method="GET", headers=None):
        connection = HTTPConnection(url.hostname, url.port, timeout=3)
        try:
            connection.request(method, url.path + route, headers=headers or {})
            response = connection.getresponse()
            return response.status, response.read(), response.headers
        finally:
            connection.close()

    def test_offline_file_open_uses_fresh_read_only_session_until_parent_eof(self):
        previous = None
        for selection in (self.project, self.project / "plan.json"):
            child = self.start(selection)
            url = urlsplit(child.stdout.readline().decode().strip())
            self.assertEqual((url.scheme, url.hostname), ("http", "127.0.0.1"))
            self.assertRegex(url.path, r"^/[A-Za-z0-9_-]{32}/$")
            if previous:
                self.assertNotEqual(url.path, previous.path)
                self.assertEqual(self.request(url._replace(path=previous.path), "runs")[0], 404)
            status, data, headers = self.request(url, "latest/summary")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(data)["candidate"], self.candidate)
            self.assertEqual(headers["Referrer-Policy"], "no-referrer")
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
            self.assertEqual(self.request(url, "jobs/session")[0], 404)
            self.assertEqual(self.request(url, "jobs", method="POST",
                                          headers={"Origin": f"http://{url.netloc}"})[0], 404)
            for bad in ({"Origin": "https://example.org"}, {"Host": "example.org"}):
                self.assertEqual(self.request(url, "runs", headers=bad)[0], 404)
            self.assertEqual(self.request(url._replace(path="/"), "runs")[0], 404)
            child.stdin.close()
            self.assertEqual(child.wait(timeout=5), 0)
            with self.assertRaises(OSError):
                self.request(url, "runs")
            self.assertEqual(child.stdout.read(), b"")
            self.assertEqual(child.stderr.read(), b"")
            previous = url

    def test_invalid_selections_never_echo_private_paths_or_start_a_service(self):
        for selection in (self.root, self.project / "model.py", self.root / "absent"):
            child = self.start(selection)
            self.assertEqual(child.wait(timeout=5), 1)
            self.assertEqual(child.stdout.read(), b"unavailable\n")
            self.assertEqual(child.stderr.read(), b"")
        for invalid in ("", ".", "plan.json", None, ["not a path"]):
            with self.assertRaises(ValueError):
                project_root(invalid)

    def test_project_marker_is_accepted_without_executing_project_files(self):
        marker = self.project / ".mango.json"
        marker.write_text("{}")
        self.assertEqual(project_root(str(marker)), self.project.resolve())
        (self.root / "mango.py").write_text("raise RuntimeError('unsafe import')")
        child = self.start(marker)
        child.stdin.close()
        self.assertEqual(child.wait(timeout=5), 0)
        self.assertTrue(child.stdout.read().startswith(b"http://127.0.0.1:"))
        self.assertEqual(child.stderr.read(), b"")
