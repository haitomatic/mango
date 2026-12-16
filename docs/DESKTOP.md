# Desktop architecture

**Use a thin desktop host with the operating system’s webview and a packaged local Mango service.** Desktop and browser share the Studio UI and renderer. Both use the same project format and verification code as the terminal. Browser Studio stays available independently.

M6.1 selected this architecture on 15 December 2026. On the test Mac, separating the renderer’s inner loops cut the dense assembly’s median WebKit draw from 128 ms to 16 ms. The system webview also used less resident memory and saved 173 MiB in the test installer. Bundling Chromium would give us more control over browser versions, at a substantial cost on this machine.

## What we measured

An Apple M3 Mac with 16 GiB RAM running macOS 26.7.4 opened the same two projects in an AppKit WKWebView and a Playwright-managed Chromium window. Both used a 1120 × 700 viewport, 2× display scale and a 1786 × 896 canvas. The [original six runs](../benchmarks/results/desktop-macos.jsonl) used the wheel from [PR #53](https://github.com/keivalya/mango/pull/53). The [follow-up results](../benchmarks/results/desktop-macos-m61.jsonl) include a diagnostic run on the original loops and 18 paired runs on one new installed wheel.

| Project | Client | Launch | Draw p50 / p95 | Median interval | Sampled peak RSS |
| --- | --- | ---: | ---: | ---: | ---: |
| Doodle · 17,899 faces | WKWebView | 697 ms | 8 / 9 ms | 17 ms | 352 MiB |
| Doodle | Chromium | 772 ms | 15.2 / 16.4 ms | 16.7 ms | 1,069 MiB |
| Doodle Power · 288,439 faces | WKWebView | 1,057 ms | 16 / 18 ms | 17 ms | 469 MiB |
| Doodle Power | Chromium | 1,184 ms | 23.9 / 26.0 ms | 24.4 ms | 1,278 MiB |

Each cell gives the median of four fresh client launches. Memory used four separate launches per project. Each engine went first twice in each set. All accepted runs matched the original candidate, part and face counts, canvas size, coverage and reset pixel hash. Opening Review and pressing Escape restored keyboard focus. Runs with a hidden window were discarded and repeated.

- **Launch** ends at the first keyboard orbit draw. It includes the client launcher and page load. The service was already listening, Swift compilation was complete and filesystem caches could be warm. The Chromium launcher includes Node and Playwright.
- **Draw** measures the shared CPU renderer during 40 full-resolution right-arrow turns. Each launch drops the first five samples. The interval runs from one draw start to the next. Pointer dragging uses a separate resolution. These timings do not measure input-to-display latency.
- **Memory** sums resident sizes in a single snapshot roughly every 100 ms, then takes the largest complete snapshot in each run. It includes AppKit and the three new WebKit content, GPU and network helpers, or the Chromium browser and its descendants. It excludes the shared Python service, automation driver and detached crash reporters. Shared pages can count multiple times and short peaks can be missed. Treat RSS as a comparative signal.

### Why Power was slow

| Power, median milliseconds per draw | Projection | Triangles | Contact shading | Canvas transfer | Total draw |
| --- | ---: | ---: | ---: | ---: | ---: |
| WebKit, original loops | 6 | 116 | 6 | 1 | 129 |
| WebKit, separated loops | 2 | 11 | 1 | <1 | 16 |
| Chromium, original loops | 1.9 | 13.3 | 7.7 | 0.3 | 24.4 |
| Chromium, separated loops | 2.2 | 13.5 | 7.6 | 0.3 | 24.5 |

One instrumented pair per revision isolated the slowdown to triangle processing. [The renderer](../.agents/skills/mango/scripts/raster.js) now gives projection, triangle drawing and contact shading separate functions and passes the triangle buffers directly. It preserves arithmetic, resolution, depth tests, section cuts and picking. Stage medians need not sum to the whole draw. Setup is included in the total. WebKit reported whole milliseconds. The experiment shows which code change helped, without establishing an internal compiler cause.

### Packaging

[Temporary unsigned macOS packages](../benchmarks/results/desktop-macos-packages.json) shared 492.9 MiB of staged Python 3.12.8, Mango and CAD dependencies. Both used the same wheel as the follow-up timings.

| Client | Client files | Full payload | Compressed .pkg |
| --- | ---: | ---: | ---: |
| Compiled AppKit host using system WebKit | 0.11 MiB | 493.0 MiB | 135.9 MiB |
| Chromium browser bundle | 365.0 MiB | 858.0 MiB | 309.2 MiB |

The [package probe](../tools/desktop_packages.py) imports Mango and build123d from the staged runtime, builds both packages with `pkgbuild`, checks their contents with `pkgutil` and removes them. Payload measures regular file bytes, excluding symlinks. The client comparison uses the study’s Swift executable and the local Chrome for Testing app. It excludes operating system libraries, compilers, benchmark drivers, signing and the future desktop wrapper. These are size probes only. Neither package is installed or distributed.

## Reproduce locally

Use an unlocked Mac with Swift, Node.js, a local Playwright installation with its Chromium browser, uv-managed standalone Python 3.12 and cached dependencies. Set `NODE_PATH` to the directory containing the installed `playwright` module if Node cannot find it. Run from the repository root.

```sh
export UV_OFFLINE=1
study=$(mktemp -d)
node tools/desktop/chromium.cjs --check
uv build --wheel --out-dir "$study/dist"
uv venv --python 3.12 "$study/env"
uv export --frozen --no-hashes --no-emit-project --no-dev --format requirements-txt --output-file "$study/constraints.txt"
wheel=$(find "$study/dist" -name '*.whl')
python="$study/env/bin/python"
uv pip install --python "$python" --constraint "$study/constraints.txt" "$wheel"
project=/path/to/completed/project
"$python" -I tools/desktop_study.py "$project" --wheel "$wheel"
"$python" -I tools/desktop_study.py "$project" --wheel "$wheel" --chromium-first 2
"$python" -I tools/desktop_study.py "$project" --wheel "$wheel" --profile
"$python" -I tools/desktop_study.py "$project" --wheel "$wheel" --memory
"$python" -I tools/desktop_packages.py --wheel "$wheel"
```

Use the same reviewable version, display, power settings and wheel for each pair. Repeat the two launch orders twice for timing and again with `--memory`. Supply the actual Mac display scale to `--chromium-first`. Keep each window visible and avoid starting other WebKit apps. macOS launches WebKit helpers outside the host’s process tree. The sampler excludes existing helpers and rejects duplicate matches or a run without a complete sample.

Use `--inspect` for hands-on exploration and close each window to continue. Use `--engine webkit` or `--engine chromium` to diagnose a single client. Chromium alone can run on a compatible POSIX desktop. The runner checks installed Studio assets against the wheel and serves each window from a fresh read-only loopback session. It passes the private URL over standard input. An invalid comparison exits 1. A single client cannot establish cross-engine parity, and matching images alone cannot establish engineering correctness.

## M6.2 handoff

1. **Host.** Target Tauri 2 for a small cross-platform window using WKWebView on macOS, WebView2 on Windows and WebKitGTK on Linux. M6.1 measured the macOS engine prototypes only. Validate the real wrapper’s file picker, keyboard navigation, display changes and offline startup before enabling project changes.
2. **Local service.** Start the packaged Python service as a child process. Give the window a fresh session through a private channel, restrict navigation to the session origin and keep credentials, filesystem access and provider execution in the service. Tear down owned processes on close and recover from either process exiting.
3. **Continuity.** Open a CLI project, resume a paused job, reopen it in the terminal and compare evidence. Race two edits against one candidate and verify exactly one succeeds. Preserve drafts on cancellation and restart.
4. **Platform decision.** Repeat the dense scene and memory study on each native host. Investigate any pixel, focus or recovery failure, or sustained Power p95 draws over a proposed 33 ms budget. Keep browser Studio available while fixing gaps. Reconsider a bundled browser on a platform only if its system webview cannot meet those requirements.
5. **Release.** Re-run [native qualification](GUIDE.md#qualify-a-software-release) on the same release wheel and reference archives. The previous wheel still lacks Linux and Windows reports. Verify clean install, update, rollback, uninstall and project preservation separately on each platform.
