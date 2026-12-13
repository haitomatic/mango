import json
import tempfile
import threading
import unittest
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlsplit

from mango import cli, studio, workflow
from mango.studio_jobs import managed
from test_web_studio import make_run


@contextmanager
def api(project, trial=None):
    server, url = studio.server(project, trial=trial)
    origin = url.rstrip("/").rsplit("/", 1)[0]
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
    thread.start()

    def call(route, body=None, **headers):
        conn = HTTPConnection("127.0.0.1", server.server_port, timeout=45)
        try:
            defaults = {"Origin": origin, "Content-Type": "application/json"}
            if trial:
                defaults["X-Mango-Token"] = trial.token
            conn.request("GET" if body is None else "POST", urlsplit(url).path + route,
                         None if body is None else json.dumps(body), {**defaults, **headers})
            res = conn.getresponse()
            data = res.read()
            if res.getheader("Content-Type") == "application/json":
                data = json.loads(data)
            return res.status, data
        finally:
            conn.close()

    try:
        yield call
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_read_only_and_workspace_boundary(self):
        self.assertTrue(cli.arguments(["studio", "--doodle-jobs"]).doodle_jobs)
        self.assertFalse(cli.arguments(["studio", "doodle"]).doodle_jobs)
        make_run(self.root, "001")
        with api(self.root) as call:
            self.assertIn(b'data-workspace="review"', call("")[1])
            self.assertEqual(call("jobs/session")[0], 404)
            self.assertEqual(call("doodle.json")[0], 404)
            self.assertEqual(call("jobs", {"request": "a"})[0], 404)
        for value in ("../project", "f" * 32):
            with self.assertRaises(ValueError), managed(value, self.root):
                self.fail("Opened an unmanaged project")

    def test_rejections_do_not_start_work(self):
        with managed(root=self.root) as trial, api(trial.project, trial) as call:
            with self.assertRaises(workflow.locks.Busy), managed(trial.workspace.name, self.root):
                self.fail("Opened two writers")
            self.assertEqual(call("jobs/session")[1]["token"], trial.token)
            self.assertIn(b'data-workspace="doodle"', call("")[1])
            self.assertIsNone(call("jobs/session")[1]["job"])
            status, preview = call("doodle.json")
            self.assertEqual(status, 200)
            self.assertEqual(preview["name"], "Doodle")
            self.assertTrue(all(part["points"] and part["faces"] for part in preview["meshes"]))
            self.assertIn("marker", {part["id"] for part in preview["meshes"]})
            self.assertEqual(call("latest/summary")[0], 404)
            for headers, expected in [
                ({"Origin": "null"}, 404), ({"Host": "other"}, 404),
                ({"X-Mango-Token": "bad"}, 403), ({"Content-Type": "text/plain"}, 400),
            ]:
                self.assertEqual(call("jobs", {"request": "a"}, **headers)[0], expected)
            for field in ("path", "command", "prompt", "project", "base", "operation"):
                self.assertEqual(call("jobs", {"request": "a", field: "other"})[0], 400)
            self.assertEqual(call("jobs", {"request": "x" * 2000})[0], 413)
            self.assertEqual(call("jobs/" + "e" * 32)[0], 404)
            self.assertEqual(call("jobs/session")[1]["job"], None)
            self.assertFalse((trial.project / "runs").exists())

    def test_stop_reopen_resume_and_replay(self):
        with managed(root=self.root) as trial, api(trial.project, trial) as call:
            identifier, token = trial.workspace.name, trial.token
            status, data = call("jobs", {"request": "first"})
            self.assertEqual(status, 202)
            job = data["job"]
            self.assertEqual(call("jobs", {"request": "first"})[1], data)
            self.assertEqual(call("jobs", {"request": "other"})[0], 409)
            self.assertEqual(call(f"jobs/{job}/stop", {"request": "stop"})[0], 202)
            self.assertIn(b'"interrupted"', call(f"jobs/{job}/events")[1])
        with managed(identifier, self.root) as trial, api(trial.project, trial) as call:
            self.assertEqual(call("jobs/session")[1]["job"], job)
            route = f"jobs/{job}/resume"
            self.assertEqual(call(route, {"request": "retry"}, **{"X-Mango-Token": token})[0], 403)
            status, data = call(route, {"request": "retry"})
            self.assertEqual(status, 202)
            next_job = data["job"]
            self.assertNotEqual(next_job, job)
            status, stream = call(f"jobs/{next_job}/events?after=1")
            self.assertEqual(status, 200)
            events = [json.loads(line[6:]) for line in stream.splitlines() if line.startswith(b"data: ")]
            self.assertEqual([e["sequence"] for e in events], list(range(2, len(events) + 2)))
            self.assertEqual(events[-1]["state"], "completed")
            self.assertEqual(call(f"jobs/{next_job}")[1], events[-1])
            self.assertEqual(call(f"jobs/{next_job}/events?after=999")[0], 409)
            self.assertEqual(call("latest/summary")[0], 200)

    def test_design_session(self):
        from unittest.mock import patch
        from mango.design_jobs import Design
        from test_workflow import BRIEF, response

        self.enterContext(patch.object(workflow.providers, "installed", return_value=["codex"]))
        generate = self.enterContext(patch.object(workflow.providers, "generate"))
        generate.side_effect = [response(75), response(70)]
        with managed(root=self.root, design=Design()) as trial, api(trial.project, trial) as call:
            identifier = trial.workspace.name
            self.assertIn(b'data-workspace="design"', call("")[1])
            body = {"request": "one", "prompt": BRIEF}
            for changes in ({"prompt": " "}, {"prompt": "x"*3001}, {"path": "."}, {"model": "bad"}):
                self.assertEqual(call("jobs", {**body, **changes})[0], 400)
            generate.assert_not_awaited()
            status, first = call("jobs", body)
            self.assertEqual(status, 202)
            self.assertIn(b'"completed"', call("jobs/" + first["job"] + "/events")[1])
            base = call("latest/summary")[1]["candidate"]
            change = {"request": "two", "base": base, "prompt": "Make it 70 mm wide", "part": "base"}
            self.assertEqual(call("jobs", {**change, "part": "../base"})[0], 400)
            self.assertEqual(call("jobs", {**change, "part": "missing"})[0], 409)
            self.assertEqual(call("jobs", {**body, "part": "base"})[0], 400)
            generate.assert_awaited_once()
            status, second = call("jobs", change)
            self.assertEqual(status, 202)
            self.assertEqual(call("jobs", change)[1], second)
            self.assertIn(b'"completed"', call("jobs/" + second["job"] + "/events")[1])
            self.assertEqual(call("jobs", {**change, "request": "stale"})[0], 409)
            self.assertEqual(call("jobs", {**change, "part": "other"})[0], 409)
            self.assertIn("Revision for part base (Base plate)", generate.await_args.args[1])
            self.assertIn(BRIEF, generate.await_args.args[1])
            self.assertIn(change["prompt"], generate.await_args.args[1])
            self.assertEqual(generate.await_count, 2)
        with managed(identifier, self.root, design=Design()) as trial, api(trial.project, trial) as call:
            self.assertEqual(call("jobs/session")[1]["turns"], [BRIEF, "Base plate · Make it 70 mm wide"])
            self.assertEqual(call("jobs/session")[1]["replies"]["2"]["run"], "002")
            self.assertEqual(call("jobs/session")[1]["replies"]["2"]["part"], "base")
            self.assertEqual(len(call("runs")[1]), 2)
            self.assertEqual(call("002/model")[1]["size"][0], 70)

    def test_correct_a_recorded_failure_and_reopen(self):
        from unittest.mock import patch
        from mango.design_jobs import Design
        from test_workflow import BRIEF, response

        self.enterContext(patch.object(workflow.providers, "installed", return_value=["codex"]))
        generate = self.enterContext(patch.object(workflow.providers, "generate"))
        generate.side_effect = [response(90)] * workflow.ATTEMPTS
        with managed(root=self.root, design=Design()) as trial, api(trial.project, trial) as call:
            identifier = trial.workspace.name
            status, created = call("jobs", {"request": "one", "prompt": BRIEF})
            self.assertIn(b'"failed"', call("jobs/" + created["job"] + "/events")[1])
            shown = call("attempts")[1]
            self.assertEqual([row["id"] for row in shown], ["003", "002", "001"])
        # The failure shown before a restart can still be corrected after it.
        generate.side_effect = [response(75)]
        with managed(identifier, self.root, design=Design()) as trial, api(trial.project, trial) as call:
            self.assertEqual(call("jobs/session")[1]["job"], created["job"])
            fix = {"request": "fix", "prompt": "Keep the plate within 80 mm", "correct": created["job"],
                   "attempt": shown[0]["attempt"], "check": "base_width", "part": "base"}
            for changes in ({"check": None}, {"attempt": "003"}, {"part": "../base"}, {"base": "001-" + "a" * 12}):
                self.assertEqual(call("jobs", {**fix, **changes})[0], 400, changes)
            partial = {k: v for k, v in fix.items() if k != "part"}
            self.assertEqual(call("jobs", partial)[0], 400)
            for changes in ({"attempt": shown[1]["attempt"]}, {"part": "other"}, {"check": "other"}):
                self.assertEqual(call("jobs", {**fix, **changes, "request": "x"})[0], 409, changes)
            self.assertEqual(generate.await_count, workflow.ATTEMPTS)
            status, corrected = call("jobs", fix)
            self.assertEqual(status, 202)
            self.assertIn(b'"completed"', call("jobs/" + corrected["job"] + "/events")[1])
        with managed(identifier, self.root, design=Design()) as trial, api(trial.project, trial) as call:
            session = call("jobs/session")[1]
            self.assertEqual(session["turns"][-1], "Base plate · Keep the plate within 80 mm")
            reply = session["replies"][str(len(session["turns"]))]
            self.assertEqual(reply["corrects"], {"run": "003", "attempt": shown[0]["attempt"], "check": "base_width"})
            self.assertEqual([row["id"] for row in call("runs")[1]], ["004"])
            self.assertEqual(call("attempts")[1][0], shown[0])
            for run in ("003", "004"):
                self.assertEqual(call(run + "/summary")[0], 200)
                self.assertEqual(call(run + "/model")[0], 200)
            checks = {row["id"]: row["status"] for row in call("003/summary")[1]["decision"]["checks"]}
            self.assertEqual(checks["base_width"], "fail")
