# Desktop study

M6.1 starts with a read-only comparison of the same installed Studio in a native macOS WKWebView and a Playwright-managed Chromium window. Both open an existing project through Mango's loopback service. Use this to test drawing and interaction before choosing an application shell. Shell selection and release approval remain open.

## Open a project

The paired study needs an unlocked Mac, Swift with AppKit and WebKit, Node.js, Playwright with its Chromium browser, Python 3.12 and uv. Playwright is a development dependency. Use an existing installation or install it separately from the project. The commands below assume a POSIX shell in the repository root.

```sh
study=$(mktemp -d)
npm install --prefix "$study" playwright
export NODE_PATH="$study/node_modules"
"$study/node_modules/.bin/playwright" install chromium
uv build --out-dir "$study/dist"
uv venv --python 3.12 "$study/env"
wheel=$(find "$study/dist" -name '*.whl')
uv pip install --python "$study/env/bin/python" "$wheel"
"$study/env/bin/python" -I tools/desktop_study.py /path/to/project --wheel "$wheel" --inspect
```

Use a project with a completed, reviewable build. Keep the window visible. With `--inspect`, close each window after exploring the model to continue. Omit the flag to close the windows automatically and print a JSON report. Add `--engine webkit` or `--engine chromium` to open just one. The Chromium prototype can also run on a POSIX desktop with a compatible browser. The native prototype requires macOS.

The runner checks Studio assets against the wheel. It passes a fresh loopback address over standard input and closes the server when each window exits. Neither prototype starts a build or signs in to a provider. Use a new process for each repetition and keep the same wheel, project version, screen, window size and power settings.

## Read the report

- `launchMs` runs from starting the client process through the first keyboard orbit draw. This includes the client launcher, page load and drawing. The server is already listening and Swift compilation is excluded.
- `drawMs` and `intervalMs` report median and 95th percentile drawing time and time between draw starts. The shared probe sends 40 right-arrow turns and drops the first five samples. These are full-resolution keyboard moves. Pointer dragging uses a different resolution.
- `pixels` hashes the reset canvas. Check the canvas dimensions, display scale, visible parts, face count and nontransparent pixel count before investigating a mismatch. A different hash merits inspection. It cannot establish whether a design meets its brief.
- `focusRestored` checks that Review takes focus and Escape restores the original control. The runner flags a hidden window, an empty model, lost focus, a changed candidate or a mismatch between windows. A failed study exits 1. A single-window success cannot establish parity.

## First local results

On 15 December 2026, both windows opened Doodle and Doodle Power on the same arm64 Mac using the installed wheel from [PR #53](https://github.com/keivalya/mango/pull/53). Both used 2× scale and a 1786 × 896 backing canvas. All [six paired runs](../benchmarks/results/desktop-macos.jsonl) matched the candidate, visible geometry, pixel coverage and reset pixel hash. Every run returned focus to Review after Escape.

Each timing below is the median of three launches. Each launch used a fresh client process with WebKit first. The filesystem cache could be warm. The measurements include client startup overhead and exclude package installation and server startup.

| Project | Window | Launch | Draw p50 / p95 | Median draw interval |
| --- | --- | ---: | ---: | ---: |
| Doodle · 17,899 faces | WKWebView | 774 ms | 8 / 9 ms | 17 ms |
| Doodle | Chromium | 825 ms | 15.1 / 16.2 ms | 16.6 ms |
| Doodle Power · 288,439 faces | WKWebView | 1,492 ms | 128 / 145 ms | 130 ms |
| Doodle Power | Chromium | 1,204 ms | 24.2 / 25.6 ms | 24.6 ms |

On Doodle, both windows delivered a frame about every 17 ms. On Power, Chromium drew the same geometry in about one fifth the time. Investigate that difference on WebKit before choosing a shell. Earlier attempts with mismatched scales or a locked display are excluded. The study now checks for both conditions.

## Before choosing a shell

1. Profile the native slowdown on the dense assembly and separate projection, shading and canvas transfer. Repeat with the launch order reversed to check cache effects. Preserve the same camera, pixel hash and geometry.
2. Measure total resident memory including renderer processes, installed size and installer size with real packages. Exercise keyboard navigation, file dialogs, scaling across displays, offline startup and crash recovery.
3. Recheck the agreed release wheel and three reference archives on native Windows and Linux. Keep original platform reports with the matching wheel. Follow the [qualification procedure](GUIDE.md#qualify-a-software-release) and retain the separate rotary intervention ledger.
4. Record the decision and tradeoffs before adding editing, account access, updates or distribution. Keep browser Studio available throughout.
