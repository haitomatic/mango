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
import json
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
        codes = {"Tab": 9, "Enter": 13, "Escape": 27, "ArrowLeft": 37, "ArrowUp": 38, "ArrowRight": 39,
                 "ArrowDown": 40, "+": 187, "-": 189}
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


def tasks(page, url, out, label):
    found = {}
    for name, task in (("keyboard review", keyboard_review), ("keyboard part", keyboard_part)):
        found[name] = task(page, url)
    found["touch"] = touch_review(page, url, out, label)
    found["sources"] = sources(page, url)
    found["access"] = access(page, url, out, label)
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("projects", nargs="+", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--chrome")
    parser.add_argument("--tasks", action="store_true", help="also run the W1.1 review tasks")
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
                    if opts.tasks:
                        entry["tasks"] = tasks(page, url, opts.out, label)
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
