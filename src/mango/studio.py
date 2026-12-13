"""Serve only reviewed snapshots on a temporary loopback URL. Never execute project content."""

import hashlib
import json
import secrets
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import SKILL, runner

ASSETS = Path(__file__).parent / "web"
STATIC = {
    "": ("index.html", "text/html"),
    "studio.css": ("studio.css", "text/css"),
    "studio.js": ("studio.js", "text/javascript"),
    "viewport.js": ("viewport.js", "text/javascript"),
}
DOWNLOADS = {
    "assembly.step",
    "costs.csv",
    "energy.csv",
    "connections.csv",
    "balance.json",
    "quantities.csv",
}
MODEL_TAG = b'<script type="application/json" id="model">'


def encode(data):
    return json.dumps(data, allow_nan=False, separators=(",", ":")).encode()


def read(run, name, hashes=None):
    # All names here are code constants, never manifest-supplied paths.
    path = run / name
    if any(p.is_symlink() for p in (run.parent, run, path.parent, path)) or not path.is_file():
        raise ValueError("Missing or linked artifact")
    data = path.read_bytes()
    if hashes is not None and hashlib.sha256(data).hexdigest() != hashes.get(name):
        raise ValueError("Artifact differs from manifest")
    return data


def artifact(run, name, candidate):
    manifest = read(run, "manifest.json")
    if candidate != run.name + "-" + hashlib.sha256(manifest).hexdigest()[:12]:
        raise ValueError("Run changed. Restart Studio.")
    hashes = json.loads(manifest)
    if name == "manifest.json":
        return manifest
    if name in DOWNLOADS:
        return read(run, name, hashes)
    if name == "model":
        # Older builds embed centered meshes in an offline HTML viewer. Extract JSON only.
        data = read(run, "preview.html", hashes).partition(MODEL_TAG)[2].partition(b"</script>")[0]
        return encode(json.loads(data))
    if name != "summary":
        raise ValueError("Unknown artifact")
    summary = {
        "candidate": candidate,
        "intent": read(run, "source/intent.txt", hashes).decode(),
        "checks": json.loads(read(run, "report.json", hashes))["checks"],
        "downloads": sorted(DOWNLOADS.intersection(hashes)),
    }
    for key in ("balance", "energy", "costs"):
        if key + ".json" in hashes:
            summary[key] = json.loads(read(run, key + ".json", hashes))
    return encode(summary)


def server(project):
    runs = {row["run"]: row["candidate"] for row in runner.history(project) if row["candidate"]}
    if not runs:
        raise ValueError("Build a reviewable run before opening Studio.")
    prefix = "/" + secrets.token_urlsafe(24) + "/"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass  # Do not log the session URL.

        def do_GET(self):
            host = f"127.0.0.1:{self.server.server_port}"
            if (
                self.headers.get("Host") != host
                or not self.path.startswith(prefix)
                or self.headers.get("Origin", f"http://{host}") != f"http://{host}"
            ):
                self.send_error(404)
                return
            route = self.path[len(prefix) :]
            mime = "application/json"
            download = None
            try:
                if route in STATIC:
                    filename, mime = STATIC[route]
                    data = (ASSETS / filename).read_bytes()
                elif route == "raster.js":
                    data = (SKILL / "scripts/raster.js").read_bytes()
                    mime = "text/javascript"
                elif route == "runs":
                    data = encode([{"id": k, "candidate": v} for k, v in runs.items()])
                else:
                    number, _, name = route.partition("/")
                    if number not in runs:
                        raise ValueError("Unknown run")
                    data = artifact(project / "runs" / number, name, runs[number])
                    if name in DOWNLOADS or name == "manifest.json":
                        mime = "application/octet-stream"
                        download = name
            except (ValueError, KeyError, TypeError, OSError, AttributeError):
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'",
            )
            if download:
                self.send_header("Content-Disposition", f'attachment; filename="{download}"')
            self.end_headers()
            self.wfile.write(data)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    return httpd, f"http://127.0.0.1:{httpd.server_port}{prefix}"


def serve(project, launch):
    httpd, url = server(project)
    with httpd:
        print(f"Mango Studio · {url}\nRead only. Press Ctrl+C to stop.", flush=True)
        if launch:
            webbrowser.open(url)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
