import hashlib
import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlsplit

from mango import studio


class StudioTests(unittest.TestCase):
    def test_loopback_allowlist_and_manifest(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            run = project / "runs/001"
            (run / "source").mkdir(parents=True)
            payloads = {
                "report.json": b'{"status":"review","checks":[]}',
                "preview.html": studio.MODEL_TAG + b'{"meshes":[]}</script><script>bad()</script>',
                "source/intent.txt": b"test brief",
                "source/model.py": b"private",
            }
            for name, data in payloads.items():
                (run / name).write_bytes(data)
            hashes = {k: hashlib.sha256(v).hexdigest() for k, v in payloads.items()}
            (run / "manifest.json").write_text(json.dumps(hashes))
            httpd, url = studio.server(project)
            prefix = urlsplit(url).path

            def get(path, headers=None):
                conn = HTTPConnection("127.0.0.1", httpd.server_port, timeout=3)
                try:
                    conn.request("GET", path, headers=headers or {})
                    res = conn.getresponse()
                    return res.status, res.read()
                finally:
                    conn.close()

            with httpd:
                worker = threading.Thread(target=httpd.serve_forever, args=(0.01,))
                worker.start()
                try:
                    self.assertEqual(get(prefix + "001/model"), (200, b'{"meshes":[]}'))
                    self.assertEqual(json.loads(get(prefix + "001/summary")[1])["intent"], "test brief")
                    self.assertEqual(get("/runs")[0], 404)
                    for path in (
                        "001/source/model.py",
                        "001/preview.html",
                        "001/../report.json",
                        "002/model",
                    ):
                        self.assertEqual(get(prefix + path)[0], 404)
                    for field in ("Host", "Origin"):
                        self.assertEqual(get(prefix + "runs", {field: "example.org"})[0], 404)
                    (run / "source/intent.txt").write_text("changed")
                    self.assertEqual(get(prefix + "001/summary")[0], 404)
                    (run / "preview.html").unlink()
                    (run / "preview.html").symlink_to(run / "source/model.py")
                    self.assertEqual(get(prefix + "001/model")[0], 404)
                finally:
                    httpd.shutdown()
                    worker.join()
