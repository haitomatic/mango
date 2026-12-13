#!/usr/bin/env python3
"""Walk a first-time user's journey through Studio with scripted provider replies and real CAD.

    uv run --frozen python tools/studio_journey.py --out DIR [--size desktop-1440] [--size phone-390] [--doodle]

The journey follows the W3 exit test in docs/PLAN.md:
- create a drawing cart, reload while it plans, then stop and resume;
- see its failure, correct it and confirm the fix;
- replay the motion, change one part and compare;
- open the failed run from History, reload, and check the result with `mango status`.

Each action is a real click, tap or key press, counted per task. Time spent waiting for the provider and CAD is
measured separately. No provider account or network is used: the replies come from tests/test_workflow.py.
Projects are made under DIR, beside the screenshots and a journey.json for each size. The exit status is
non-zero when a check fails. --doodle also times the offline Doodle start. It needs a local Chrome or
Chromium; pass --chrome PATH if it is not found.
"""

import argparse
import asyncio
import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "src"), str(REPO / "tests")]
import studio_check as c  # noqa: E402

BRIEF = "A small cart that draws a 50 mm straight line with a pen"
# The visible control whose text matches, scrolled into view, with whether a click there would reach it.
FIND = """((re, scope) => {
  const rx = new RegExp(re), root = document.querySelector(scope) || document.body;
  const seen = (e) => e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden';
  const e = [...root.querySelectorAll('button, summary, a')]
    .find((e) => seen(e) && !e.disabled && rx.test(e.textContent.trim().replace(/\\s+/g, ' ')));
  if (!e) return null;
  e.scrollIntoView({block: 'nearest', inline: 'nearest'});
  const r = e.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
  const hit = document.elementFromPoint(x, y);
  return {x, y, w: r.width, h: r.height, text: e.textContent.trim().replace(/\\s+/g, ' '),
    covered: !(hit && (hit === e || e.contains(hit)))};
})"""
VISIBLE = """[...document.querySelectorAll('button, summary, a')].filter((e) => e.getClientRects().length
  && getComputedStyle(e).visibility !== 'hidden' && !e.closest('[hidden]') && e.textContent.trim())
  .map((e) => e.textContent.trim().replace(/\\s+/g, ' ').slice(0, 40))"""
STATUS = "document.querySelector('#design strong')?.textContent"
SUBMIT = "document.querySelector('#design form button')?.textContent"
CARD = "document.getElementById('result').innerText"
PANEL = "document.getElementById('body').innerText"


class Journey:
    """Counts what a person would do, and records what they would see."""

    def __init__(self, page, out, touch):
        self.page, self.out, self.touch = page, out, touch
        self.tasks, self.issues, self.task = [], [], None

    def begin(self, name):
        self.task = {"task": name, "actions": [], "waits": [], "checks": [], "seen": {}}
        self.tasks.append(self.task)
        print(f"\n== {name}")

    def _point(self, x, y, *, navigate=False):
        if self.touch:
            self.page.send("Input.dispatchTouchEvent", type="touchStart", touchPoints=[{"x": x, "y": y}])
            self.page.send("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
        else:
            for kind in ("mousePressed", "mouseReleased"):
                self.page.send("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)
        if not navigate:
            self.page.evaluate(c.FRAME)
        time.sleep(0.15)

    def _act(self, text):
        self.task["actions"].append(text)
        print("  ", text)

    def press(self, pattern, scope="body", *, navigate=False):
        found = self.page.evaluate(f"{FIND}({json.dumps(pattern)}, {json.dumps(scope)})")
        if not found:
            self.shot("missing")
            raise AssertionError(f"No visible control matching {pattern}: {self.page.evaluate(VISIBLE)}")
        if found["covered"]:
            self.issue(f"'{found['text']}' is covered where a person would {'tap' if self.touch else 'click'}")
        if self.touch and min(found["w"], found["h"]) < 44:
            self.issue(f"'{found['text']}' is {found['w']:.0f} × {found['h']:.0f} px, under the 44 px target")
        self._point(found["x"], found["y"], navigate=navigate)
        self._act(("tap " if self.touch else "click ") + found["text"])

    def press_model(self):
        """An empty spot of the model, as a person does to dismiss something floating over it."""
        self._point(24, 96)
        self._act("tap the model" if self.touch else "click the model")

    def type(self, text):
        if not self.page.evaluate("document.activeElement === document.querySelector('#design textarea')"):
            x, y = self.page.centre("#design textarea")
            self._point(x, y)
            self._act("tap the request box" if self.touch else "click the request box")
        self.page.evaluate("document.querySelector('#design textarea').select()")
        self.page.send("Input.insertText", text=text)
        self._act(f"type “{text}”")

    def key(self, key):
        self.page.key(key)
        self.page.evaluate(c.FRAME)
        self._act("key " + key)

    def wait(self, label, expression, timeout=300):
        start = time.monotonic()
        try:
            self.page.wait(expression, timeout)
        except TimeoutError:
            self.shot("timeout")
            raise AssertionError(f"Timed out waiting for {label}")
        spent = round(time.monotonic() - start, 1)
        self.task["waits"].append([label, spent])
        print(f"   wait {label}: {spent} s")

    def check(self, name, ok, detail=""):
        self.task["checks"].append([name, bool(ok), str(detail)[:400]])
        print(("   PASS " if ok else "   FAIL ") + name + (f" :: {str(detail)[:200]}" if detail != "" else ""))
        if not ok:
            self.issue(f"{name}: {str(detail)[:200]}")

    def see(self, name, expression):
        value = self.page.evaluate(expression)
        self.task["seen"][name] = value
        return value

    def issue(self, text):
        self.issues.append([self.task["task"], text])
        print("   ISSUE", text)

    def shot(self, name):
        self.page.evaluate(c.FRAME)
        time.sleep(0.2)
        self.page.screenshot(self.out / f"{len(self.tasks):02d}-{name}.png")


def commands(workspace):
    with sqlite3.connect(f"file:{workspace / 'jobs.db'}?mode=ro", uri=True) as db:
        return [row[0] for row in db.execute("SELECT operation FROM commands ORDER BY rowid")]


def serve(trial):
    from mango import studio

    httpd, url = studio.server(trial.project, trial=trial)
    threading.Thread(target=httpd.serve_forever, args=(0.05,), daemon=True).start()
    return httpd, url


def doodle(j, root):
    from mango.studio_jobs import managed

    j.begin("Start offline with Doodle")
    with managed(root=root) as trial:
        httpd, url = serve(trial)
        try:
            j.page.send("Page.navigate", url=url)
            j.wait("welcome", "!!document.querySelector('button')", 30)
            j.shot("doodle-welcome")
            j.see("first view", VISIBLE)
            j.press("^Try Doodle$")
            j.wait("Doodle build", "!document.body.dataset.trial && "
                   "document.querySelector('canvas')?.style.visibility === 'visible'", 600)
            j.shot("doodle-result")
            j.check("Doodle reaches a result", "ready" in j.see("result", CARD), j.task["seen"]["result"])
        finally:
            httpd.shutdown()


def design(j, root, hold):
    from mango.design_jobs import Design
    from mango.studio_jobs import managed

    page = j.page
    with managed(root=root, design=Design()) as trial:
        httpd, url = serve(trial)
        project, workspace = trial.project, trial.workspace
        try:
            j.begin("First visit")
            page.send("Page.navigate", url=url)
            j.wait("prompt", "!!document.querySelector('#design textarea')", 30)
            j.wait("interactive preview", "!!document.querySelector('#starter:not([hidden])')", 15)
            j.shot("first-visit")
            j.see("first view", VISIBLE)

            j.type(BRIEF)
            j.press("^Try Doodle", navigate=True)
            j.wait("example", "!!document.querySelector('#back-design')", 20)
            j.wait("example built", "document.getElementById('result').innerText.includes('ready')", 60)
            j.shot("example")
            j.press("^Back to design$", navigate=True)
            j.wait("draft", "!!document.querySelector('#design textarea:not(:disabled)')", 20)
            j.check("Doodle keeps the draft", page.evaluate("document.querySelector('#design textarea').value") == BRIEF)
            j.check("Doodle leaves the design empty", not trial.call(trial.read, "jobs/session")["job"])
            j.begin("Create and watch it build")
            hold.set()
            j.press("^Create$")
            j.wait("building", f"{SUBMIT} === 'Stop'", 30)
            j.shot("building")
            j.check("Progress names a stage", j.see("status", STATUS) not in ("", "Saving…"), page.evaluate(STATUS))

            j.begin("Reload while it plans")
            page.send("Page.reload")
            j.wait("reattached", f"{SUBMIT} === 'Stop'", 30)
            j.check("The page rejoins the same job", commands(workspace) == ["create"], commands(workspace))

            j.begin("Stop and resume")
            j.press("^Stop$")
            j.wait("paused", f"{SUBMIT} === 'Resume'", 30)
            j.shot("paused")
            j.see("status", STATUS)
            hold.clear()
            j.press("^Resume$")
            j.wait("a design and two repairs, each built", f"{STATUS} === 'Design needs a change'")
            j.check("Stopping and resuming repeated nothing", commands(workspace) == ["create", "stop", "resume"],
                    commands(workspace))

            j.begin("See the failure")
            j.wait("failed run", "/failed/.test(document.getElementById('revision').textContent)", 30)
            j.shot("failure")
            card = j.see("card", CARD)
            j.check("The card names the failed requirement", "R1" in card, card)
            j.check("Try correction leads the card",
                    page.evaluate("document.querySelector('#actions button')?.textContent") == "Try correction",
                    j.see("first view", VISIBLE))

            j.begin("Correct the failure")
            j.press("^Try correction$", "#actions")
            j.shot("aimed")
            j.check("The prompt holds a proposal for the part that failed",
                    "within 1 mm" in j.see("proposal", "document.querySelector('#design textarea').value")
                    and j.see("target", "document.getElementById('target-part').textContent").startswith("pen"),
                    j.task["seen"])
            j.press("^Correct$")
            j.wait("the correction, built", f"{SUBMIT} === 'Update' && !document.body.hasAttribute('data-building')")
            j.shot("corrected")
            card = j.see("card", CARD)
            j.check("The result says the failed check now passes, with its earlier value",
                    "Motion path passes" in card and "in run 003, now" in card, card)

            j.begin("Find the earlier value in the evidence")
            j.press("^Review$", "#actions")
            j.press("^Technical details", "#body")
            j.press("^Checks", "#body")
            j.press("Motion path", "#body")
            j.shot("evidence")
            j.check("The evidence shows the value before the correction", "Before" in j.see("evidence", PANEL)
                    and "Run 003" in j.task["seen"]["evidence"], j.task["seen"]["evidence"])
            j.press("^×$", "#panel")

            j.begin("Replay the motion")
            j.press("^Review$", "#actions")
            j.press("^Play motion$", "#body")
            j.wait("playback", "!document.getElementById('playbar').hidden", 30)
            j.press("^Play$", "#playbar")
            time.sleep(1.4)
            j.shot("playing")
            j.check("Playback reaches the end", "1.00 s / 1.00 s" in j.see("clock", "document.getElementById('playbar')"
                                                                          ".innerText"), j.task["seen"]["clock"])
            j.press("^Back$", "#playbar")
            if not page.evaluate("document.getElementById('panel').hidden"):
                j.press("^×$", "#panel")

            j.begin("Change one part and compare")
            # The cart's flat deck is visible just left of the pen at the default camera.
            x, y = page.centre("article > canvas")
            j._point(x - 24, y)
            j._act("select the deck in 3D")
            j.press("^Change this part$", "#body")
            j.type("Make the deck 70 mm wide")
            j.press("^Update$")
            j.wait("the change, built", f"{SUBMIT} === 'Update' && !document.body.hasAttribute('data-building')")
            j.shot("revision")
            j.press("^Compare$", "#design")
            j.check("Select, change and compare in five actions", len(j.task["actions"]) <= 5)
            j.wait("comparison", "!!document.querySelector('#comparison')?.open", 30)
            time.sleep(0.4)
            j.shot("compare")
            compare = j.see("compare", "document.getElementById('comparison').innerText")
            j.check("Compare reports the 78 → 70 mm width", "78 → 70 mm" in compare, compare)
            j.begin("Switch versions and return")
            j.press("^Before$", "#comparison")
            j.check("Before is selected", page.evaluate("document.querySelector('#comparison [aria-pressed=true]').textContent") == "Before")
            j.press("^After$", "#comparison")
            j.key("Escape")
            j.press("^Conversation$", "#design")
            j.shot("conversation")
            j.press_model()
            j.check("Conversation closes when the model is clicked",
                    not page.evaluate("document.querySelector('#design details').open"))

            j.begin("Open the failed run from History and return")
            j.press("^Review$", "#actions")
            j.press("^History", "#body")
            j.press("^Run 003", "#body")
            j.wait("run 003", "/003 · failed/.test(document.getElementById('revision').textContent)", 30)
            j.shot("run-003")
            j.press("^Run 005", "#body")
            j.wait("run 005", "!/003/.test(document.getElementById('revision').textContent)", 30)
            j.press("^×$", "#panel")

            j.begin("Reload and continue")
            page.send("Page.reload")
            j.wait("reopened", f"{SUBMIT} === 'Update'", 60)
            text = j.see("conversation", "document.querySelector('#design ol').textContent")
            j.check("Conversation keeps every request and the corrected run",
                    "Corrects motion path from run 003" in text and "Make the deck 70 mm wide" in text, text)

            approval(j, project)
            j.begin("Agree with the terminal")
            summary = page.evaluate("fetch('latest/summary').then((r) => r.json())")
            status = subprocess.run([str(Path(sys.executable).with_name("mango")), "status", str(project)],
                                    capture_output=True, text=True, timeout=300, cwd=REPO)
            j.check("mango status reports the version Studio shows",
                    summary.get("candidate") and summary["candidate"] in status.stdout, status.stdout[-300:])
            j.check("Each request ran once", commands(workspace) == ["create", "stop", "resume", "correct", "revise"],
                    commands(workspace))
            targets = {r.name: json.loads((r / "source/plan.json").read_text())["motion"]["target"]
                       for r in sorted((project / "runs").iterdir())}
            j.check("Every run kept the requested line and its 1 mm limit",
                    len(targets) == 5 and len({json.dumps(t) for t in targets.values()}) == 1, targets)
        finally:
            httpd.shutdown()


def approval(j, project):
    """Use the browser's actual download and compare it with the local release."""
    from mango import runner

    j.begin("Approve and save the reviewed version")
    page = j.page
    destination = j.out / "downloads"
    destination.mkdir(exist_ok=True)
    page.send("Page.setDownloadBehavior", behavior="allow", downloadPath=str(destination.resolve()))
    before = runner.snapshot(project)
    j.press("^Review$", "#actions")
    j.press("^Approve design$", "#body")
    j.shot("approval")
    j.check("Confirmation identifies the displayed candidate",
            page.evaluate("document.querySelector('.release code').textContent") == before.candidate)
    j.press("^←$", "#panel")
    j.check("Back leaves the version unapproved", not runner.snapshot(project).archive)
    j.press("^Approve design$", "#body")
    j.press("^Confirm approval$", "#body")
    j.wait("approved", "document.querySelector('#body').innerText.includes('Save approved ZIP')", 60)
    j.shot("approved")
    j.press("^Save approved ZIP$", "#body")
    j.wait("verified", "document.querySelector('#body').innerText.includes('Files verified')", 30)
    after = runner.snapshot(project)
    saved = destination / after.archive.name
    for _ in range(100):
        if saved.is_file():
            break
        time.sleep(0.1)
    j.check("Browser ZIP matches the approved terminal archive",
            after.candidate == before.candidate and saved.read_bytes() == after.archive.read_bytes())
    j.press("^×$", "#panel")


def run(size, out, chrome, with_doodle):
    from mango import workflow
    from test_workflow import cart

    out.mkdir(parents=True, exist_ok=True)
    hold = threading.Event()
    narrower = json.loads(cart(143))
    narrower["geometry"]["deck"]["steps"][0]["size"][0] = 70
    # Three replies that overshoot the line, the correction that draws it, then a narrower deck.
    replies = [cart(172)] * workflow.ATTEMPTS + [cart(143), json.dumps(narrower)]

    async def generate(provider, prompt, model=None):
        while hold.is_set():  # Planning until the person stops it
            await asyncio.sleep(0.05)
        return replies.pop(0)

    with patch.object(workflow.providers, "installed", return_value=["codex"]), \
            patch.object(workflow.providers, "generate", side_effect=generate), \
            tempfile.TemporaryDirectory() as profile:
        process, port = c.launch(chrome, profile)
        page = c.open_page(port, "about:blank")
        page.send("Page.enable")
        page.send("Runtime.enable")
        c.emulate(page, size)
        j = Journey(page, out, c.VIEWPORTS[size][3])
        try:
            if with_doodle:
                doodle(j, out / "doodle")
            design(j, out / "design", hold)
        except Exception as exc:  # Report how far the journey got
            j.issue(f"The journey stopped: {exc}"[:600])
        finally:
            process.terminate()
            process.wait(10)
    (out / "journey.json").write_text(json.dumps({"size": size, "tasks": j.tasks, "issues": j.issues}, indent=1))
    print(f"\n== {size}")
    for task in j.tasks:
        passed = sum(1 for _, ok, _ in task["checks"] if ok)
        waited = sum(w for _, w in task["waits"])
        print(f"{task['task']}: {len(task['actions'])} actions, {passed}/{len(task['checks'])} checks, "
              f"{waited:.0f} s waiting")
    for task, text in j.issues:
        print(f"ISSUE [{task}] {text}")
    return not j.issues


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--size", action="append", choices=sorted(c.VIEWPORTS), help="repeatable")
    parser.add_argument("--doodle", action="store_true", help="also time the offline Doodle start")
    parser.add_argument("--chrome")
    opts = parser.parse_args(argv)
    chrome = c.chrome_path(opts.chrome)
    results = [run(size, opts.out.resolve() / size, chrome, opts.doodle)
               for size in opts.size or ["desktop-1440", "phone-390"]]
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
