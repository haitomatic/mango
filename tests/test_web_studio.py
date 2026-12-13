import hashlib
import json
import tempfile
import threading
import unittest
import zipfile
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlsplit

from mango import studio

PLAN = {"requirements": [{"id": "R1", "text": "Stay under 120 mm."}], "checks": []}
BALANCE = {
    "status": "estimate",
    "margin_mm": 3.45,
    "margin_lower_mm": -18.3,
    "parts": [{"id": "deck", "mass_g": 35, "source": "estimated"}],
}
CHECKS = [
    {"id": "width", "requirement": "R1", "status": "pass", "value": 113, "unit": "mm", "detail": "113 mm (max 119.9)"},
    {"id": "static_balance", "status": "manual", "detail": "Estimated support margin 3.45 mm."},
]


def make_run(project, number, extra=None):
    """A recorded run whose source snapshot matches the project, as a build leaves it."""
    run = project / "runs" / number
    (run / "source").mkdir(parents=True)
    sources = {"intent.txt": b"brief", "plan.json": json.dumps(PLAN).encode(), "model.py": b"x", "guide.md": b"g"}
    for name, data in sources.items():
        (project / name).write_bytes(data)
    payloads = {
        "report.json": json.dumps({"format_version": 1, "status": "review", "checks": CHECKS}).encode(),
        "preview.html": studio.MODEL_TAG + b'{"meshes":[]}</script>',
        **{"source/" + k: v for k, v in sources.items()},
        **(extra or {}),
    }
    for name, data in payloads.items():
        (run / name).write_bytes(data)
    hashes = {k: hashlib.sha256(v).hexdigest() for k, v in payloads.items()}
    (run / "manifest.json").write_text(json.dumps(hashes))
    return number + "-" + hashlib.sha256((run / "manifest.json").read_bytes()).hexdigest()[:12]


@contextmanager
def session(project):
    httpd, url = studio.server(project)
    prefix = urlsplit(url).path

    def get(path, headers=None):
        conn = HTTPConnection("127.0.0.1", httpd.server_port, timeout=3)
        try:
            conn.request("GET", prefix + path, headers=headers or {})
            res = conn.getresponse()
            return res.status, res.read()
        finally:
            conn.close()

    with httpd:
        worker = threading.Thread(target=httpd.serve_forever, args=(0.01,))
        worker.start()
        try:
            yield get
        finally:
            httpd.shutdown()
            worker.join()


class StudioTests(unittest.TestCase):
    def test_summary_carries_same_history_and_retains_selection(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            first = make_run(project, "001")
            with session(project) as get:
                self.assertEqual(json.loads(get("latest/summary")[1])["candidate"], first)
                second = make_run(project, "002")
                earlier = json.loads(get("001/summary")[1])
                self.assertEqual(earlier["candidate"], first)
                self.assertEqual(earlier["decision"]["state"], "previous")
                self.assertEqual(earlier["history"], json.loads(get("runs")[1]))
                self.assertEqual(earlier["history"][0]["candidate"], second)
                self.assertEqual(json.loads(get("latest/summary")[1])["candidate"], second)

    def test_invalid_receipt_does_not_break_history(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            make_run(project, "001")
            (project / "releases").mkdir()
            with zipfile.ZipFile(project / "releases/v001.zip", "w") as archive:
                archive.writestr("approval.json", "[]")
            with session(project) as get:
                summary = json.loads(get("latest/summary")[1])
                self.assertFalse(summary["history"][0]["approved"])
                self.assertFalse(summary["decision"]["approval"]["allowed"])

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

    def test_each_run_gets_the_shared_summary(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            make_run(project, "001")
            make_run(project, "002", {"balance.json": json.dumps(BALANCE).encode()})
            with session(project) as get:
                runs = json.loads(get("runs")[1])
                self.assertEqual([(r["id"], r["current"], r["approved"]) for r in runs],
                                 [("002", True, False), ("001", False, False)])
                latest = json.loads(get("002/summary")[1])
                self.assertEqual(latest["requirements"], PLAN["requirements"])
                found = latest["decision"]
                self.assertEqual(found["state"], "ready")
                self.assertEqual(found["finding"]["title"], "Balance needs review")
                self.assertEqual([a["label"] for a in found["actions"]], ["Review balance", "Inspect", "Export draft"])
                # Approval stays in the terminal even when the run could be approved there.
                self.assertTrue(found["approval"]["allowed"])
                earlier = json.loads(get("001/summary")[1])["decision"]
                self.assertEqual(earlier["state"], "previous")
                self.assertEqual(earlier["actions"][0], {"id": "latest", "label": "Return to latest"})
                # A changed study is named. The rest of the run stays readable.
                (project / "runs/002/balance.json").write_text("{}")
                changed = json.loads(get("002/summary")[1])
                self.assertEqual(changed["decision"]["state"], "missing")
                self.assertIn("balance.json", changed["decision"]["headline"])
                self.assertNotIn("balance", changed)

    def test_freshness_and_new_runs_are_checked_while_open(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            make_run(project, "001")
            with session(project) as get:
                self.assertEqual(json.loads(get("001/summary")[1])["decision"]["state"], "ready")
                # An edit made while Studio is open shows on the next read, not after a restart.
                (project / "plan.json").write_text("{}")
                self.assertEqual(json.loads(get("001/summary")[1])["decision"]["state"], "stale")
                self.assertFalse(json.loads(get("runs")[1])[0]["current"])
                # A rebuild is listed first, and the earlier run points to it.
                make_run(project, "002")
                self.assertEqual([(r["id"], r["current"]) for r in json.loads(get("runs")[1])],
                                 [("002", True), ("001", False)])
                earlier = json.loads(get("001/summary")[1])["decision"]
                self.assertEqual((earlier["state"], earlier["actions"][0]["id"]), ("previous", "latest"))
                # A newer build that failed is never offered, and the newest reviewable run says so.
                (project / "runs/003").mkdir()
                (project / "runs/003/report.json").write_text(
                    json.dumps({"format_version": 1, "status": "failed", "checks": []})
                )
                self.assertEqual([r["id"] for r in json.loads(get("runs")[1])], ["002", "001"])
                self.assertEqual(get("003/summary")[0], 404)
                found = json.loads(get("002/summary")[1])["decision"]
                self.assertEqual(found["state"], "previous")
                self.assertIn("did not reach review", found["headline"])

    def test_an_approved_run_and_an_edited_design(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            candidate = make_run(project, "001")
            (project / "releases").mkdir()
            with zipfile.ZipFile(project / "releases/v001.zip", "w") as archive:
                archive.writestr("approval.json", json.dumps({"candidate": candidate}))
            with session(project) as get:
                self.assertTrue(json.loads(get("runs")[1])[0]["approved"])
                found = json.loads(get("001/summary")[1])["decision"]
                self.assertEqual((found["state"], found["revision"]), ("approved", "Run 001 · approved"))
                self.assertEqual(found["actions"][-1]["label"], "Export files")
            (project / "plan.json").write_text("{}")
            with session(project) as get:
                found = json.loads(get("001/summary")[1])["decision"]
                self.assertEqual(found["state"], "stale")
                self.assertFalse(found["approval"]["allowed"])
