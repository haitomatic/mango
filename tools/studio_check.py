#!/usr/bin/env python3
"""Open Mango Studio in headless Chrome and check its layout and review tasks at several sizes.

    uv run --frozen python tools/studio_check.py PROJECT [PROJECT ...] --out DIR

Each project must already have a reviewable run. The check starts a read-only Studio session,
drives Chrome through its DevTools protocol, and writes screenshots and studio-check.json to
DIR. It needs a local Chrome or Chromium; pass --chrome PATH if it is not found. No network
access, provider account or WebGL is used. Keep the output local: vendor models appear in it.
"""

import argparse
import base64
import csv
import json
import math
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

# Width, height, device scale and touch. Zoom at 200% halves the CSS width of a 1440 px window.
VIEWPORTS = {
    "desktop-1440": (1440, 900, 1, False),
    "desktop-1024": (1024, 768, 1, False),
    "tablet-768": (768, 1024, 1, True),
    "phone-390": (390, 844, 3, True),
    "phone-320": (320, 640, 2, True),
    "zoom-200": (720, 450, 2, False),
}
CHROME = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "google-chrome",
    "chromium",
    "chromium-browser",
    "chrome",
)

# Visible controls outside repeated part rows. A list of parts counts as one selection task.
METRICS = """(() => {
  const shown = (el) => {
    if (el.closest("[hidden]") || el.closest("details:not([open]) > :not(summary)")) return false;
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none" &&
      r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth;
  };
  const all = [...document.querySelectorAll("button, a[href], select, summary, input:not([type=hidden])")]
    .filter(shown);
  const label = (el) => (el.getAttribute("aria-label") || el.textContent || el.value || "").trim().replace(/\\s+/g, " ");
  const rows = all.filter((el) => el.closest("#parts, [data-rows]"));
  const controls = all.filter((el) => !rows.includes(el)).map(label);
  if (rows.length) controls.push("(part list)");
  const small = all.filter((el) => { const r = el.getBoundingClientRect(); return r.height < 44 || r.width < 44; })
    .map(label);
  const canvas = document.querySelector("canvas").getBoundingClientRect();
  const main = document.querySelector("main").getBoundingClientRect();
  const scroller = document.scrollingElement;
  const active = document.activeElement;
  return {
    controls,
    small,
    model_share: +((canvas.width * canvas.height) / (main.width * main.height)).toFixed(3),
    model_width_share: +(canvas.width / main.width).toFixed(3),
    horizontal_scroll: scroller.scrollWidth > scroller.clientWidth + 1,
    focus: active ? (active.id || active.tagName.toLowerCase()) + (active.textContent ? ":" + label(active).slice(0, 40) : "") : null,
    text: document.body.innerText.slice(0, 2000),
  };
})()"""


def chrome_path(explicit):
    for candidate in (explicit,) if explicit else CHROME:
        found = shutil.which(candidate) or (candidate if Path(candidate).is_file() else None)
        if found:
            return found
    raise SystemExit("Chrome not found. Pass --chrome PATH.")


class Page:
    """A minimal DevTools client over one WebSocket. Enough for evaluation, input and screenshots."""

    def __init__(self, url):
        parts = urlsplit(url)
        self.sock = socket.create_connection((parts.hostname, parts.port), timeout=30)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall(
            (
                f"GET {parts.path} HTTP/1.1\r\nHost: {parts.netloc}\r\nUpgrade: websocket\r\n"
                f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
            ).encode()
        )
        self.buffer = bytearray()
        while b"\r\n\r\n" not in self.buffer:
            self.buffer += self.sock.recv(4096)
        head, _, rest = bytes(self.buffer).partition(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise ConnectionError(head.decode(errors="replace"))
        self.buffer = bytearray(rest)
        self.count = 0

    def _read(self, size):
        while len(self.buffer) < size:
            chunk = self.sock.recv(1 << 20)
            if not chunk:
                raise ConnectionError("DevTools closed the connection")
            self.buffer += chunk
        data = bytes(self.buffer[:size])
        del self.buffer[:size]
        return data

    def _message(self):
        payload = bytearray()
        while True:
            first, second = self._read(2)
            size = second & 0x7F
            if size == 126:
                size = int.from_bytes(self._read(2), "big")
            elif size == 127:
                size = int.from_bytes(self._read(8), "big")
            data = self._read(size)
            if first & 0x0F == 8:
                raise ConnectionError("DevTools closed the connection")
            if first & 0x0F in (9, 10):
                continue
            payload += data
            if first & 0x80:
                return json.loads(payload)

    def send(self, method, **params):
        self.count += 1
        body = json.dumps({"id": self.count, "method": method, "params": params}).encode()
        header = bytearray([0x81])
        if len(body) < 126:
            header.append(0x80 | len(body))
        elif len(body) < 1 << 16:
            header += bytes([0x80 | 126]) + len(body).to_bytes(2, "big")
        else:
            header += bytes([0x80 | 127]) + len(body).to_bytes(8, "big")
        mask = os.urandom(4)
        masked = bytes(byte ^ mask[i % 4] for i, byte in enumerate(body))
        self.sock.sendall(bytes(header) + mask + masked)
        while True:
            message = self._message()
            if message.get("id") == self.count:
                if "error" in message:
                    raise RuntimeError(f"{method}: {message['error']}")
                return message.get("result", {})

    def evaluate(self, expression):
        result = self.send("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in result:
            raise RuntimeError(result["exceptionDetails"].get("exception", {}).get("description", expression))
        return result["result"].get("value")

    def wait(self, expression, timeout=30):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.evaluate(expression):
                return
            time.sleep(0.05)
        raise TimeoutError(expression)

    def key(self, key, shift=False):
        codes = {"Tab": 9, "Enter": 13, "Escape": 27, "PageUp": 33, "PageDown": 34, "End": 35, "Home": 36,
                 "ArrowLeft": 37, "ArrowUp": 38, "ArrowRight": 39, "ArrowDown": 40, "+": 187, "-": 189}
        text = {"Enter": "\r"}.get(key, key if len(key) == 1 else "")
        params = {
            "key": key,
            "code": "Key" + key.upper() if key.isalpha() and len(key) == 1 else key,
            "windowsVirtualKeyCode": codes.get(key, ord(key.upper()[0])),
            "modifiers": 8 if shift else 0,
        }
        self.send("Input.dispatchKeyEvent", type="keyDown" if text else "rawKeyDown", text=text, **params)
        self.send("Input.dispatchKeyEvent", type="keyUp", **params)

    def centre(self, selector):
        box = self.evaluate(
            f"(() => {{ const e = document.querySelector({json.dumps(selector)});"
            " e.scrollIntoView({block: 'nearest'}); const r = e.getBoundingClientRect();"
            " return [r.left + r.width / 2, r.top + r.height / 2]; })()"
        )
        return box

    def click(self, selector):
        x, y = self.centre(selector)
        for kind in ("mousePressed", "mouseReleased"):
            self.send("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)

    def tap(self, selector):
        x, y = self.centre(selector)
        self.send("Input.dispatchTouchEvent", type="touchStart", touchPoints=[{"x": x, "y": y}])
        self.send("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])

    def screenshot(self, path):
        data = self.send("Page.captureScreenshot", format="png")["data"]
        path.write_bytes(base64.b64decode(data))


def launch(chrome, profile):
    process = subprocess.Popen(
        [
            chrome,
            "--headless=new",
            "--remote-debugging-port=0",
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-background-networking",
            "--disable-sync",
            "--metrics-recording-only",
            "--hide-scrollbars",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    port_file = Path(profile) / "DevToolsActivePort"
    for _ in range(300):
        if port_file.is_file() and port_file.read_text().strip():
            return process, int(port_file.read_text().split()[0])
        time.sleep(0.05)
    process.kill()
    raise SystemExit("Chrome did not open its DevTools port")


def open_page(port, url):
    request = Request(f"http://127.0.0.1:{port}/json/new?{url}", method="PUT")
    with urlopen(request, timeout=10) as response:
        target = json.loads(response.read())
    return Page(target["webSocketDebuggerUrl"])


def ready(page):
    page.wait("document.querySelector('canvas')?.style.visibility === 'visible'", 60)
    page.wait("new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => done(true))))")


def emulate(page, name):
    width, height, scale, touch = VIEWPORTS[name]
    page.send(
        "Emulation.setDeviceMetricsOverride",
        width=width,
        height=height,
        deviceScaleFactor=scale,
        mobile=touch and width < 700,
    )
    page.send("Emulation.setTouchEmulationEnabled", enabled=touch, maxTouchPoints=5 if touch else 1)


def baseline(page, url, out, label):
    """Record what each size shows by default, before any interaction."""
    rows = {}
    for name in VIEWPORTS:
        emulate(page, name)
        page.send("Page.navigate", url=url)
        ready(page)
        page.screenshot(out / f"{label}-{name}.png")
        rows[name] = page.evaluate(METRICS)
    return rows


FRAME = "new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => done(true))))"
FOCUS = """(() => { const a = document.activeElement; if (!a || a === document.body) return "";
  return a.id || a.dataset.action || (a.textContent || "").trim().replace(/\\s+/g, " ").slice(0, 40); })()"""
STATE = """(() => ({
  panel: document.getElementById("panel").hidden ? "" : document.getElementById("panel-title").textContent,
  inspecting: document.body.dataset.mode === "inspect",
  result: !document.getElementById("result").hidden,
  shown: document.getElementById("body").innerText.slice(0, 600),
}))()"""


class Steps:
    """Count every key press or tap a task needs, and record each check it makes."""

    def __init__(self, page):
        self.page, self.count, self.checks = page, 0, []

    def key(self, key, shift=False):
        self.count += 1
        self.page.key(key, shift)
        self.page.evaluate(FRAME)

    def tab_to(self, expression, limit=40):
        for _ in range(limit):
            self.key("Tab")
            if self.page.evaluate(f"(() => {{ const a = document.activeElement; return !!a && ({expression}); }})()"):
                return
        raise AssertionError(f"Tab never reached {expression}")

    def tap(self, selector):
        self.count += 1
        self.page.tap(selector)
        self.page.evaluate(FRAME)

    def expect(self, name, expression):
        value = self.page.evaluate(expression)
        self.checks.append({"check": name, "ok": bool(value)})
        if not value:
            state = self.page.evaluate(STATE)
            raise AssertionError(f"{name}: {expression} · {json.dumps(state)[:400]}")

    def snapshot(self, name):
        self.page.evaluate(FRAME)
        self.page.evaluate(f"window.__{name} = document.querySelector('canvas').toDataURL()")

    def same(self, name):
        self.page.evaluate(FRAME)
        return f"document.querySelector('canvas').toDataURL() === window.__{name}"


def keyboard_review(page, url):
    """Reach the leading finding, its evidence and back again with the keyboard only."""
    emulate(page, "desktop-1440")
    page.send("Page.navigate", url=url)
    ready(page)
    s = Steps(page)
    s.snapshot("start")
    s.tab_to("a.dataset.action === 'review'")
    s.key("Enter")
    s.expect("Review opens one panel", "document.getElementById('panel-title').textContent === 'Review'")
    s.expect("Focus moves into the panel", "document.activeElement.id === 'panel-title'")
    s.tab_to("a.dataset.action === 'details'")
    s.key("Enter")
    s.expect("Technical details open on demand", "document.getElementById('panel-title').textContent === 'Technical details'")
    s.tab_to("a.closest('#body') && a.classList.contains('primary')")
    s.key("Enter")
    s.expect("Evidence replaces the panel", "!document.getElementById('back').hidden")
    s.expect("A supporting file is named", "/\\.json|\\.csv|\\.step/.test(document.getElementById('body').innerText)")
    s.key("Escape")
    s.expect("Escape goes back one level", "document.getElementById('panel-title').textContent === 'Technical details'")
    s.expect("Focus returns to the evidence button", "document.activeElement.classList.contains('primary')")
    s.key("Escape")
    s.expect("Focus returns to details", "document.activeElement.dataset.action === 'details'")
    s.key("Escape")
    s.expect("Escape closes the panel", "document.getElementById('panel').hidden")
    s.expect("Focus returns to Review", "document.activeElement.dataset.action === 'review'")
    s.expect("The camera is unchanged", s.same("start"))
    return {"steps": s.count, "checks": s.checks}


def keyboard_part(page, url):
    """Find a part, isolate it and restore the assembly and camera with the keyboard only."""
    emulate(page, "desktop-1440")
    page.send("Page.navigate", url=url)
    ready(page)
    s = Steps(page)
    s.snapshot("start")
    s.tab_to("a.dataset.action === 'inspect'")
    s.key("Enter")
    s.expect("Inspect lists the parts", "document.getElementById('panel-title').textContent.startsWith('Parts')")
    s.expect("Inspection shows four view controls", "!document.getElementById('viewbar').hidden")
    s.tab_to("a.closest('[data-rows=parts]') && /motor|Pololu/i.test(a.textContent)")
    s.key("Enter")
    s.expect("Part metadata starts hidden", "!!document.querySelector('#body details:not([open])')")
    s.tab_to("a.tagName === 'SUMMARY'")
    s.key("Enter")
    s.expect("The part opens", "/Part ID/.test(document.getElementById('body').innerText)")
    s.snapshot("selected")
    s.tab_to("a.textContent === 'Show only this part'")
    s.key("Enter")
    s.expect("Isolate leaves one part", "/Show all/.test(document.getElementById('body').innerText)")
    s.tab_to("a.textContent === 'Show all'")
    s.key("Enter")
    s.expect("Show all restores the earlier camera", s.same("selected"))
    s.key("Escape")
    s.expect("Escape returns to the list", "document.getElementById('panel-title').textContent.startsWith('Parts')")
    s.key("Escape")
    s.expect("Escape closes the panel", "document.getElementById('panel').hidden")
    s.key("Escape")
    s.expect("Escape leaves inspection", "document.body.dataset.mode !== 'inspect'")
    s.expect("Focus returns to Inspect", "document.activeElement.dataset.action === 'inspect'")
    s.expect("The assembly and camera are restored", s.same("start"))
    return {"steps": s.count, "checks": s.checks}


def touch_review(page, url, out, label):
    """The same paths with taps on a phone. Also capture the sheets for review."""
    emulate(page, "phone-390")
    page.send("Page.navigate", url=url)
    ready(page)
    s = Steps(page)
    s.snapshot("start")
    s.tap("#actions button.primary")
    s.expect("Review opens as a sheet", "document.getElementById('panel-title').textContent === 'Review'")
    page.screenshot(out / f"{label}-phone-review.png")
    s.tap("[data-action=details]")
    s.tap("[data-rows=tasks] button")
    s.expect("Checks open from Review", "document.getElementById('panel-title').textContent === 'Checks'")
    s.tap("#back")
    s.tap("#close")
    s.expect("Close restores the result", "document.getElementById('panel').hidden")
    s.tap("[data-action=inspect]")
    s.tap("[data-rows=parts] button")
    s.tap("#body summary")
    s.expect("A tapped part opens", "/Part ID/.test(document.getElementById('body').innerText)")
    page.screenshot(out / f"{label}-phone-part.png")
    s.tap("#body .inline button.primary")
    s.tap("#body .inline button.primary")
    s.tap("#leave")
    s.expect("Back leaves inspection", "!document.getElementById('result').hidden")
    s.expect("The camera is unchanged", s.same("start"))
    return {"steps": s.count, "checks": s.checks}


def sources(page, url):
    """Count the actions from each claim to its source file."""
    emulate(page, "desktop-1440")
    page.send("Page.navigate", url=url)
    ready(page)
    found = {}
    page.click("#actions button.primary")
    page.evaluate(FRAME)
    page.click("[data-action=details]")
    page.evaluate(FRAME)
    has_fact = page.evaluate("!!document.querySelector('[data-rows=Results] button')")
    if has_fact:
        page.click("[data-rows=Results] button")
        page.evaluate(FRAME)
        found["headline result"] = {
            "actions": 3,
            "source": page.evaluate("document.getElementById('body').innerText.match(/simulation\\.json|assembly\\.step/)?.[0] ?? ''"),
        }
        page.click("#back")
    if page.evaluate("/priced so far/.test(document.getElementById('body').innerText)"):
        page.click("[data-rows=tasks] button:nth-child(2)")
        page.evaluate(FRAME)
        page.click("[data-rows=costs] button")
        page.evaluate(FRAME)
        found["price"] = {
            "actions": 3,
            "source": page.evaluate("document.getElementById('body').innerText.match(/Seller|No quotation/)?.[0] ?? ''"),
        }
        page.click("#back")
        page.click("#back")
    energy = "[...document.querySelectorAll('#body .rows button')].find((b) => /Motion energy/.test(b.innerText))"
    page.click("[data-rows=tasks] button:nth-child(1)")
    page.evaluate(FRAME)
    if page.evaluate(f"!!{energy}"):
        page.evaluate(f"{energy}.click()")
        page.evaluate(FRAME)
        found["energy"] = {
            "actions": 4,
            "source": page.evaluate("document.getElementById('body').innerText.match(/Repeated cycles/)?.[0] ?? ''"),
        }
        page.click("#back")
    page.click("#back")
    if page.evaluate("/Review mass inputs/.test(document.getElementById('body').innerText)"):
        page.click("#body .lead button.primary")
        page.evaluate(FRAME)
        found["mass"] = {
            "actions": 2,
            "source": page.evaluate("document.getElementById('body').innerText.match(/balance\\.json/)?.[0] ?? ''"),
        }
    return found


def access(page, url, out, label):
    """Reduced motion removes transitions. Without colour every status still has words."""
    emulate(page, "desktop-1440")
    page.send("Emulation.setEmulatedMedia", features=[{"name": "prefers-reduced-motion", "value": "reduce"}])
    page.send("Emulation.setEmulatedVisionDeficiency", type="achromatopsia")
    page.send("Page.navigate", url=url)
    ready(page)
    page.click("#actions button.primary")
    page.evaluate(FRAME)
    page.click("[data-action=details]")
    page.evaluate(FRAME)
    page.screenshot(out / f"{label}-no-colour.png")
    result = {
        "transition": page.evaluate("getComputedStyle(document.querySelector('#actions button')).transitionDuration"),
        "status_words": page.evaluate(
            "!!document.querySelector('.mark') && "
            "[...document.querySelectorAll('.mark')].every((m) => m.innerText.trim().length > 1)"
        ),
    }
    page.send("Emulation.setEmulatedMedia", features=[])
    page.send("Emulation.setEmulatedVisionDeficiency", type="none")
    return result


# Keep what the viewport hands the rasteriser, so a check can compare drawn poses with the trace.
CAPTURE = """(() => {
  const draw = window.raster, main = document.querySelector("main canvas");
  window.raster = (canvas, ctx, meshes, options) => {
    if (canvas === main) window.__drawn = { meshes: meshes.map((m) => ({ id: m.id, pose: m.pose, offset: m.offset,
      shown: m.input.checked })), dots: options.dots, lines: options.lines,
      selected: options.selected ? [...options.selected] : [] };
    return draw(canvas, ctx, meshes, options);
  };
  return true;
})()"""


def files_state(project):
    return {str(p.relative_to(project)): (p.stat().st_size, p.stat().st_mtime_ns) for p in project.rglob("*") if p.is_file()}


def motion_playback(page, url, out, label, project):
    """Play a run's saved motion from Review and scrub to its last corner with the keyboard only.

    The pen drawn on screen, the dot and the readout must all agree with trace.csv, the wheels must
    turn by the recorded joint angle, and nothing in the project may change.
    """
    emulate(page, "desktop-1440")
    page.send("Page.navigate", url=url)
    ready(page)
    if not page.evaluate("fetch('latest/summary').then((r) => r.json()).then((s) => !!s.motion)"):
        return {"skipped": "no motion record"}
    run = page.evaluate("fetch('runs').then((r) => r.json()).then((rows) => rows[0].id)")
    folder = project / "runs" / run
    record = json.loads((folder / "simulation.json").read_text(encoding="utf-8"))
    rows = list(csv.DictReader((folder / "trace.csv").read_text(encoding="utf-8").splitlines()))
    corners = record["metrics"]["motion_corners"]["corners"]
    motion = page.evaluate(f"fetch('{run}/motion').then((r) => r.json()).then((m) => ({{tool: m.tool, chains: m.chains}}))")
    origin = page.evaluate(f"fetch('{run}/model').then((r) => r.json()).then((m) => m.origin_mm)")
    before = files_state(project)
    page.evaluate(CAPTURE)
    s = Steps(page)
    s.snapshot("start")
    s.tab_to("a.dataset.action === 'review'")
    s.key("Enter")
    s.tab_to("a.dataset.action === 'motion'")
    panel = page.evaluate("document.getElementById('panel-title').textContent")
    s.key("Enter")
    page.wait("!document.getElementById('playbar').hidden")
    s.expect("Playback starts paused with focus on Play",
             "document.activeElement.id === 'play' && document.activeElement.textContent === 'Play'")
    s.expect("The panel gives the model the full width", "document.getElementById('panel').hidden")
    s.tab_to("a.id === 'time'")
    tool = motion["tool"]
    heading = float(rows[0]["heading_deg"])

    def rotation(pose):
        return [[pose[3 * i + j] for j in range(3)] for i in range(3)]

    def turned(r, axis, angle):
        # Rodrigues: the trace of a rotation is 1 + 2 cos θ, and its skew part is sin θ times the axis.
        cos = (r[0][0] + r[1][1] + r[2][2] - 1) / 2
        sin = [(r[2][1] - r[1][2]) / 2, (r[0][2] - r[2][0]) / 2, (r[1][0] - r[0][1]) / 2]
        return abs(cos - math.cos(angle)) < 1e-6 and max(abs(v - math.sin(angle) * a) for v, a in zip(sin, axis)) < 1e-6

    # Page Up visits every corner. At each one the readout, the dot, the drawn pen, the body's heading
    # and every wheel must match the trace row recorded at that instant.
    for number, corner in enumerate(corners, 1):
        for _ in range(3):
            if page.evaluate(f"/Corner {number}\\b/.test(document.getElementById('time').getAttribute('aria-valuetext'))"):
                break
            s.key("PageUp")
        row = next(r for r in rows if abs(float(r["time_s"]) - corner["at_s"]) < 1e-9)
        tool_x, tool_y = float(row["tool_x_mm"]), float(row["tool_y_mm"])
        named = page.evaluate(f"/Corner {number}\\b/.test(document.getElementById('time').getAttribute('aria-valuetext'))")
        shown = page.evaluate(
            f"document.getElementById('play-status').textContent.includes('({tool_x:.2f}, {tool_y:.2f}) mm')")
        page.evaluate(FRAME)
        drawn = page.evaluate("window.__drawn")
        dot = drawn["dots"][0]["at"]
        expected = [tool_x - origin[0], tool_y - origin[1], tool["at"][2] - origin[2]]
        poses = {m["id"]: m["pose"] for m in drawn["meshes"]}
        pen = poses[tool["part"]]
        local = [a - o for a, o in zip(tool["at"], origin)]
        placed = [sum(pen[3 * i + j] * local[j] for j in range(3)) + pen[9 + i] for i in range(3)]
        ok = {
            "named": named,
            "readout": shown,
            "dot": max(abs(a - b) for a, b in zip(dot, expected)) < 1e-9,
            "pen tip": max(abs(a - b) for a, b in zip(placed, dot)) < 1e-3,
        }
        if not motion["chains"].get(tool["part"]):
            body = rotation(pen)
            ok["heading"] = turned(body, [0, 0, 1], math.radians(float(row["heading_deg"]) - heading))
            for part, chain in motion["chains"].items():
                if len(chain) == 1:
                    part_r = rotation(poses[part])
                    relative = [[sum(body[k][i] * part_r[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
                    angle = math.radians(float(row[chain[0]["joint"] + "_deg"]))
                    ok[part] = turned(relative, chain[0]["axis"], angle)
        failed = [name for name, good in ok.items() if not good]
        s.checks.append({"check": f"Corner {number} matches trace.csv at {corner['at_s']} s"
                         + (f" ({', '.join(failed)} differ)" if failed else ""), "ok": not failed})
        if number == 3:
            page.screenshot(out / f"{label}-motion-corner.png")
    page.screenshot(out / f"{label}-motion.png")
    s.key("Home")
    s.expect("Home returns to the start", "document.getElementById('clock').textContent.startsWith('0.00 s')")
    s.key("Tab", shift=True)
    s.key("Enter")
    s.expect("Play starts the clock", "document.getElementById('play').textContent === 'Pause'")
    time.sleep(0.6)
    s.key("Enter")
    s.expect("Pause stops it partway",
             "document.getElementById('play').textContent === 'Play' && !document.getElementById('clock').textContent.startsWith('0.00 s')")
    s.key("Escape")
    s.expect("Escape returns to the panel it started from",
             f"document.getElementById('panel-title').textContent === {json.dumps(panel)}")
    s.expect("Focus returns to Play motion", "document.activeElement.dataset.action === 'motion'")
    s.key("Escape")
    s.expect("The camera and parts are restored", s.same("start"))
    for check in s.checks:
        if not check["ok"]:
            raise AssertionError(check["check"])
    after = files_state(project)
    if before != after:
        raise AssertionError("Playback changed the project: " + ", ".join(sorted(set(before) ^ set(after)))[:200])
    emulate(page, "phone-390")
    page.send("Page.navigate", url=url)
    ready(page)
    page.tap("#actions [data-action=review]")
    page.evaluate(FRAME)
    page.tap("[data-action=motion]")
    page.wait("!document.getElementById('playbar').hidden")
    page.evaluate("document.getElementById('time').value = String(" + str(corners[2 if len(corners) > 2 else -1]["at_s"]) + "); "
                  "document.getElementById('time').dispatchEvent(new Event('input'))")
    page.evaluate(FRAME)
    page.screenshot(out / f"{label}-phone-motion.png")
    return {"steps": s.count, "checks": s.checks, "project_unchanged": True}


def failed_run(page, url, out, label, project):
    """Open the newest failed run from the reviewable one, review it and return, keyboard only.

    The failed run must say it failed and offer no approval. When it kept a replay, Show the failure
    must open playback at the earliest timed failure. There the readout, the dot and the drawn tool
    must match the pose the simulator recorded at that instant, and the parts it names must be
    highlighted. Nothing in the project may change.
    """
    emulate(page, "desktop-1440")
    page.send("Page.navigate", url=url)
    ready(page)
    attempts = page.evaluate("fetch('attempts').then((r) => r.json())")
    reviewable = page.evaluate("fetch('runs').then((r) => r.json())")
    if not attempts or not reviewable or int(attempts[0]["id"]) < int(reviewable[0]["id"]):
        return {"skipped": "no failed run newer than the reviewable one"}
    failed, back = attempts[0]["id"], reviewable[0]["id"]
    record = project / "runs" / failed / "simulation.json"
    timed, metrics = [], {}
    if record.is_file():
        metrics = json.loads(record.read_text(encoding="utf-8")).get("metrics", {})
        timed = sorted((m["failed_at_s"], key) for key, m in metrics.items() if m.get("failed_at_s") is not None)
    before = files_state(project)
    page.evaluate(CAPTURE)
    s = Steps(page)
    s.tab_to("a.dataset.action === 'attempt'")
    s.key("Enter")
    page.wait(f"document.getElementById('revision').textContent === 'Run {failed} · failed'")
    ready(page)
    s.expect("Focus stays on the result", "!!document.activeElement.closest('#actions')")
    s.expect("No approval or export is offered",
             "![...document.querySelectorAll('#actions button')].some((b) => /Approve|Export|Files/.test(b.textContent))")
    page.screenshot(out / f"{label}-failed.png")
    s.tab_to("a.dataset.action === 'review'")
    s.key("Enter")
    s.expect("Review says a failed run cannot be approved",
             "/A failed run cannot be approved/.test(document.getElementById('body').innerText)")
    if timed:
        first, key = timed[0]
        name = key.replace("_", " ").capitalize()
        panel = page.evaluate("document.getElementById('panel-title').textContent")
        s.tab_to("a.dataset.action === 'failure'")
        s.key("Enter")
        page.wait("!document.getElementById('playbar').hidden")
        page.evaluate(FRAME)
        s.expect(f"Show the failure opens at {key}, {first:.3f} s, with focus on the timeline",
                 f"document.activeElement.id === 'time' && document.getElementById('clock').textContent.startsWith('{first:.3f} s')"
                 f" && /{name} fails first/.test(document.activeElement.getAttribute('aria-valuetext'))")
        detail = metrics[key].get("failure")
        if detail:
            sample = detail["sample"]
            origin = page.evaluate(f"fetch('{failed}/model').then((r) => r.json()).then((m) => m.origin_mm)")
            tool = page.evaluate(f"fetch('{failed}/motion').then((r) => r.json()).then((m) => m.tool)")
            drawn = page.evaluate("window.__drawn")
            expected = [sample["tool_x_mm"] - origin[0], sample["tool_y_mm"] - origin[1], tool["at"][2] - origin[2]]
            pen = {m["id"]: m["pose"] for m in drawn["meshes"]}[tool["part"]]
            local = [a - o for a, o in zip(tool["at"], origin)]
            placed = [sum(pen[3 * i + j] * local[j] for j in range(3)) + pen[9 + i] for i in range(3)]
            dot = drawn["dots"][0]["at"]
            s.checks.append({"check": f"The dot is the recorded tool position at {first} s, not a sample's",
                             "ok": max(abs(a - b) for a, b in zip(dot, expected)) < 1e-9})
            s.checks.append({"check": "The drawn tool tip sits on the dot",
                             "ok": max(abs(a - b) for a, b in zip(placed, dot)) < 1e-3})
            s.expect("The readout gives the recorded position",
                     f"document.getElementById('play-status').textContent.includes("
                     f"'({sample['tool_x_mm']:.2f}, {sample['tool_y_mm']:.2f}) mm')")
            touching = detail["measure"] == "gap" and detail["limit"] == 0
            value = "touches" if touching else f"{detail['observed']:.3f}".rstrip("0").rstrip(".")
            s.expect(f"It states {value} against the limit and says the pose is exact",
                     f"document.getElementById('play-failure').textContent.includes({json.dumps(value)})"
                     " && /beyond the|its limit|clearance|touches/.test(document.getElementById('play-failure').textContent)"
                     " && /Exact pose at the failing instant/.test(document.getElementById('play-failure').textContent)")
            s.checks.append({"check": f"Highlights {', '.join(detail['parts'])}",
                             "ok": sorted(drawn["selected"]) == sorted(detail["parts"])})
        page.screenshot(out / f"{label}-failed-motion.png")
        s.key("PageUp")
        s.expect("Page Up moves on and clears the failure card",
                 "document.getElementById('play-failure').hidden || !/fails first/.test("
                 "document.getElementById('time').getAttribute('aria-valuetext'))")
        s.key("Escape")
        s.expect("Escape returns to the panel it started from",
                 f"document.getElementById('panel-title').textContent === {json.dumps(panel)}")
        s.expect("Focus returns to Show the failure", "document.activeElement.dataset.action === 'failure'")
    s.key("Escape")
    s.tab_to("a.dataset.action === 'reviewable'")
    s.key("Enter")
    page.wait(f"document.getElementById('revision').textContent.startsWith('Run {back}')")
    s.expect("Back returns to the reviewable run", "document.activeElement.dataset.action === 'attempt'")
    for check in s.checks:
        if not check["ok"]:
            raise AssertionError(check["check"])
    if before != files_state(project):
        raise AssertionError("Reviewing the failed run changed the project")
    return {"steps": s.count, "checks": s.checks, "project_unchanged": True}


TASKS = {
    "keyboard review": lambda page, url, out, label, project: keyboard_review(page, url),
    "keyboard part": lambda page, url, out, label, project: keyboard_part(page, url),
    "touch": lambda page, url, out, label, project: touch_review(page, url, out, label),
    "sources": lambda page, url, out, label, project: sources(page, url),
    "access": lambda page, url, out, label, project: access(page, url, out, label),
    "motion": motion_playback,
    "failed run": failed_run,
}


def tasks(page, url, out, label, project, only=None):
    return {name: task(page, url, out, label, project) for name, task in TASKS.items() if not only or name in only}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("projects", nargs="+", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--chrome")
    parser.add_argument("--tasks", action="store_true", help="also run the review tasks")
    parser.add_argument("--task", action="append", choices=sorted(TASKS), help="run only this task (repeatable)")
    opts = parser.parse_args(argv)
    from mango import studio

    opts.out.mkdir(parents=True, exist_ok=True)
    chrome = chrome_path(opts.chrome)
    report = {"chrome": subprocess.run([chrome, "--version"], capture_output=True, text=True).stdout.strip()}
    with tempfile.TemporaryDirectory() as profile:
        process, port = launch(chrome, profile)
        try:
            for project in opts.projects:
                httpd, url = studio.server(project.resolve())
                worker = threading.Thread(target=httpd.serve_forever, args=(0.05,), daemon=True)
                worker.start()
                try:
                    page = open_page(port, "about:blank")
                    page.send("Page.enable")
                    label = project.resolve().name
                    entry = {"layout": baseline(page, url, opts.out, label)}
                    if opts.tasks or opts.task:
                        entry["tasks"] = tasks(page, url, opts.out, label, project.resolve(), opts.task)
                    report[label] = entry
                finally:
                    httpd.shutdown()
                    httpd.server_close()
        finally:
            process.terminate()
            process.wait(10)
    (opts.out / "studio-check.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {opts.out / 'studio-check.json'}")


if __name__ == "__main__":
    main()
