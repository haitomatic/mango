import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import { measured, proposal } from "../src/mango/web/diagnosis.js";
import { createPlaybackView, motionMode } from "../src/mango/web/playback-view.js";
import { viewport } from "../src/mango/web/viewport.js";

// Exercise the same classic script used by Studio and the standalone HTML preview.
const script = new URL("../.agents/skills/mango/scripts/raster.js", import.meta.url);
const raster = vm.runInNewContext(readFileSync(script, "utf8") + "\nraster", { Set });

function imageContext() {
  return {
    createImageData: (width, height) => ({ width, height, data: new Uint8ClampedArray(4 * width * height) }),
    putImageData(frame) { this.frame = frame; },
    setLineDash() {},
  };
}

test("subpixel faces that cover a pixel center still draw and remain selectable", () => {
  const canvas = { width: 50, height: 50, clientWidth: 50 };
  const ctx = imageContext();
  const mesh = {
    id: "pin", input: { checked: true }, rgb: [90, 60, 15],
    points: [[-0.125, 0, 0.125], [-0.125, 0, -0.25], [0.25, 0, 0.125]], faces: [[0, 1, 2]],
  };
  const options = {
    zoom: 1, yaw: 0, tilt: 0, panX: 0, panY: 0, radius: 22,
    buffers: {}, pick: new Uint32Array(50 * 50),
  };
  raster(canvas, ctx, [mesh], options);
  const pixel = 23 * 50 + 25;
  assert.equal(options.pick[pixel], 1);
  assert.equal(ctx.frame.data[4 * pixel + 3], 255);
  for (const offset of [[0.5, 0, 0], [0, 0, 0.5]]) {
    options.pick.fill(0);
    raster(canvas, ctx, [{ ...mesh, offset }], options);
    assert.equal(options.pick.some(Boolean), false);
    assert.equal(ctx.frame.data.some(Boolean), false);
  }
});

test("profiling reports each visible mesh without changing depth, pixels or picking", () => {
  const canvas = { width: 48, height: 48, clientWidth: 48 };
  const mesh = {
    id: "plate", rgb: [120, 60, 30], input: { checked: true },
    points: [[-1, 0, -1], [1, 0, -1], [0, 0, 1]], faces: [[0, 1, 2]],
  };
  const meshes = [mesh, { ...mesh, input: { checked: false } }, { ...mesh, offset: [0.2, -1, 0] }];
  function render(onStage) {
    const buffers = {}, pick = new Uint32Array(48 * 48);
    raster(canvas, imageContext(), meshes, {
      zoom: 1, yaw: 0, tilt: 0, panX: 0, panY: 0, radius: 1, clip: 0.3, buffers, pick, onStage,
    });
    return { pixels: buffers.frame.data, depth: buffers.depth, pick };
  }
  const stages = [];
  const result = render(stage => stages.push(stage));
  assert.deepEqual(stages, ["setup", "projection", "triangles", "projection", "triangles", "shading", "transfer"]);
  assert.ok(result.pick.includes(3));
  assert.deepEqual(result, render());
});

test("projected trail segments retain both endpoints and the tool marker across frames", () => {
  const canvas = { width: 50, height: 50, clientWidth: 50 };
  const path = [], dots = [];
  const ctx = {
    ...imageContext(), beginPath() {}, fill() {}, stroke() {},
    moveTo(x, y) { path.push([x, y]); }, lineTo(x, y) { path.push([x, y]); },
    arc(x, y) { dots.push([x, y]); },
  };
  const points = [[0, 0, 0], [4, 0, 0], [4, 0, 2], [2, 0, 2]];
  const rgb = [55, 45, 35];
  const buffers = {};
  for (const panX of [0, 0.1]) {
    path.length = 0;
    raster(canvas, ctx, [], {
      zoom: 1, yaw: 0, tilt: 0, panX, panY: 0, radius: 22, buffers,
      lines: [{ points, rgb }], dots: [{ at: points.at(-1), rgb }],
    });
    const x = 25 + 50 * panX;
    assert.deepEqual(path, [[x, 23], [x + 2, 23], [x + 4, 23], [x + 4, 21], [x + 2, 21]]);
    assert.deepEqual(dots.at(-1), path.at(-1));
  }
});

test("moving frames reuse buffers without carrying depth, color or selection across frames", () => {
  const canvas = { width: 48, height: 48, clientWidth: 48 };
  const ctx = imageContext();
  const mesh = {
    id: "plate", rgb: [120, 60, 30], input: { checked: true },
    points: [[-1, 0, -1], [1, 0, -1], [0, 0, 1]], faces: [[0, 1, 2]],
  };
  const camera = { zoom: 1, yaw: 0, tilt: 0, panX: 0, panY: 0, radius: 1 };
  const buffers = {};
  const draw = (options = {}) => {
    raster(canvas, ctx, [mesh], { ...camera, ...options });
    return ctx.frame.data.slice();
  };
  const pick = new Uint32Array(48 * 48);
  const first = draw({ buffers, pick });
  assert.ok(pick.some(id => id === 1));
  assert.ok(first.some(Boolean));
  const { frame, depth, vertices } = buffers;
  mesh.input.checked = false;
  assert.equal(draw({ buffers }).some(Boolean), false);
  mesh.input.checked = true;
  mesh.pose = [1, 0, 0, 0, 1, 0, 0, 0, 1, 0.2, 0.5, 0];
  const options = { selected: new Set(["plate"]), clip: 0.3 };
  const moved = draw({ ...options, buffers });
  assert.notDeepEqual(moved, first);
  assert.deepEqual(moved, draw(options));
  assert.equal(buffers.frame, frame);
  assert.equal(buffers.depth, depth);
  assert.equal(buffers.vertices, vertices);
  canvas.width = 56;
  assert.deepEqual(draw({ buffers }), draw());
  assert.notEqual(buffers.frame, frame);
  assert.equal(buffers.depth.length, 56 * 48);
});

test("viewport skips picking during playback and clears part IDs when drawing again", t => {
  const calls = [];
  let draw;
  globalThis.requestAnimationFrame = callback => { draw = callback; };
  globalThis.ResizeObserver = class { observe() {} };
  globalThis.window = { raster: (canvas, ctx, meshes, options) => calls.push(options) };
  t.after(() => {
    delete globalThis.requestAnimationFrame;
    delete globalThis.ResizeObserver;
    delete globalThis.window;
  });
  const canvas = { getContext() {}, clientWidth: 400, clientHeight: 300 };
  const view = viewport(canvas, { select() {}, escape: () => false });
  view.redraw();
  draw();
  const ids = calls.at(-1).pick;
  ids[0] = 5;
  view.redraw();
  draw();
  assert.equal(calls.at(-1).pick, ids);
  assert.equal(ids[0], 0);
  view.stage({ center: [0, 0, 0], radius: 1 });
  view.pose(new Map(), { lines: [], dots: [], moving: true });
  draw();
  const playing = calls.at(-1);
  assert.equal(playing.pick, null);
  assert.ok(playing.buffers);
  view.redraw();
  draw();
  assert.equal(calls.at(-1).buffers, playing.buffers);
  view.stage(null);
  draw();
  assert.ok(calls.at(-1).pick);
  assert.equal(calls.at(-1).buffers, undefined);
  const comparison = viewport(canvas, { escape: () => false, fitAll: true });
  comparison.redraw();
  draw();
  assert.equal(calls.at(-1).pick, null);
});

test("closing a panel or reopening a review discards late motion results and errors", async t => {
  globalThis.document = { getElementById: () => ({}) };
  t.after(() => { delete globalThis.document; });
  const opened = [], review = { run: "002", info: {} };
  const view = createPlaybackView({
    review, panels: { push: panel => opened.push(panel.title) }, say() {},
    read: async () => { throw new Error("Missing trace"); },
  });
  const source = { isConnected: true, closest: () => null };
  const play = () => view.play({ currentTarget: source }, []);
  const cancelled = play();
  view.stop();
  await cancelled;
  const superseded = play();
  review.info = {};
  await superseded;
  const detached = play();
  source.isConnected = false;
  await detached;
  assert.deepEqual(opened, []);
  assert.equal(view.active, false);
  source.isConnected = true;
  await Promise.all([play(), play()]);
  assert.deepEqual(opened, ["Motion"]);
});

test("legacy previews retain paths, while mismatched placement never animates parts", () => {
  const record = { available: true, trace: { x_mm: [0, 1], y_mm: [0, 0] }, placement: { status: "checked" } };
  assert.deepEqual(motionMode(record, [0, 0, 0]), { showParts: true, drives: true });
  assert.deepEqual(motionMode(record, null), { showParts: false, drives: true });
  record.placement.status = "mismatch";
  assert.equal(motionMode(record, [0, 0, 0]).showParts, false);
  record.trace.x_mm[1] = 0;
  assert.match(motionMode(record, null).reason, /predates/);
  record.tool = { part: "pen" };
  assert.equal(motionMode(record, null).showParts, false);
  assert.equal(motionMode({ available: false, reason: "Missing trace" }).reason, "Missing trace");
});

test("the failure message and proposed correction use the saved measurement and limit", () => {
  const failure = { measure: "path_error", observed: 1.00001, unit: "mm", limit: 1, parts: ["marker"] };
  const name = id => id === "marker" ? "Pen" : id;
  assert.match(measured(failure, name), /Pen is 1.00001 mm .* 1 mm limit/);
  assert.equal(proposal("motion_path", failure, name), "Keep Pen within 1 mm of the requested path.");
  assert.equal(proposal("base_width", null, name, { detail: "base is too wide" }), "Fix base width. Base is too wide.");
});
