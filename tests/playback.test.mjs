import assert from "node:assert/strict";
import test from "node:test";
import { createPlayback } from "../src/mango/web/playback.js";

const ideal = {
  trace: { time_s: [0, 0.1, 0.3, 0.7, 1] },
  duration_s: 1,
  marks: [{ at_s: 0.15, kind: "failure" }, { at_s: 0.8, kind: "corner" }],
};
const fault = { marks: [{ kind: "failure", diagnosis: "Wheel stalled", at_s: 0.45 }] };
const motor = { duration_s: 0.7, marks: [], tests: [fault] };

function playback(record = ideal, when) {
  const frames = new Map(), drawn = [], traces = [];
  let serial = 0;
  const scheduler = {
    performance: { now: () => 100 },
    requestAnimationFrame(fn) { frames.set(++serial, fn); return serial; },
    cancelAnimationFrame(id) { frames.delete(id); },
  };
  const controls = createPlayback(record, when, {
    draw: (time, moving) => drawn.push([time, moving]),
    onTrace: trace => traces.push(trace),
  }, scheduler);
  function nextFrame() {
    assert.equal(frames.size, 1);
    const [id, fn] = frames.entries().next().value;
    frames.delete(id);
    return fn;
  }
  return { controls, frames, drawn, traces, nextFrame };
}

test("open the diagnosed trace by default and the ideal failure when requested", () => {
  const data = { ...ideal, motor };
  const { controls } = playback(data);
  assert.equal(controls.record, controls.tests[0]);
  assert.equal(controls.opening, fault.marks[0]);
  assert.equal(controls.time, 0.45);
  const { controls: requested } = playback(data, 0.15);
  assert.equal(requested.record, data);
  assert.equal(requested.opening, ideal.marks[0]);
  assert.equal(requested.time, 0.15);
});

test("the keyboard moves between saved samples, marked instants and endpoints", () => {
  const { controls: c, drawn } = playback();
  assert.equal(c.key("Tab"), false);
  assert.equal(drawn.length, 0);
  for (const [key, shift, expected] of [
    ["PageUp", false, 0.15], ["ArrowLeft", true, 0.1], ["ArrowUp", true, 0.3],
    ["PageUp", false, 0.8], ["PageDown", false, 0.15], ["PageDown", false, 0],
    ["End", false, 1], ["ArrowRight", false, 1], ["Home", false, 0], ["ArrowDown", false, 0],
  ]) {
    assert.equal(c.key(key, shift), true);
    assert.deepEqual(drawn.at(-1), [expected, false]);
  }
  for (let i = 0; i < 3; i++) c.key("ArrowRight");
  c.key("ArrowLeft", true);
  assert.equal(c.time, 0.1);
});

test("pause, scrub, resume and close discard queued frames even after a restart", () => {
  const { controls: c, frames, nextFrame, drawn } = playback();
  c.toggle();
  nextFrame()(2100);
  assert.deepEqual(drawn.at(-1), [0.25, true]);
  const stale = nextFrame();
  c.pause();
  assert.deepEqual(drawn.at(-1), [0.25, false]);
  c.toggle();
  stale(2300);
  assert.equal(c.time, 0.25);
  assert.equal(frames.size, 1);
  c.seek(0.95);
  assert.equal(frames.size, 0);
  c.toggle();
  nextFrame()(300);
  assert.deepEqual(drawn.at(-1), [1, false]);
  assert.equal(frames.size, 0);
  c.toggle();
  assert.deepEqual(drawn.at(-1), [0, true]);
  const late = nextFrame(), count = drawn.length;
  c.stop();
  late(400);
  assert.equal(drawn.length, count);
  assert.equal(frames.size, 0);
});

test("each playback pose reaches the viewport before the clock advances again", () => {
  const queue = new Map(), painted = [];
  let serial = 0, pending = false, pose;
  const scheduler = {
    performance: { now: () => 0 },
    requestAnimationFrame(fn) { queue.set(++serial, fn); return serial; },
    cancelAnimationFrame(id) { queue.delete(id); },
  };
  // Like the viewport, batch all redraw requests within a frame into one paint.
  function draw(time) {
    pose = time;
    if (pending) return;
    pending = true;
    scheduler.requestAnimationFrame(() => {
      pending = false;
      painted.push(pose);
    });
  }
  function tick(now) {
    for (const [id, callback] of [...queue]) {
      if (queue.delete(id)) callback(now);
    }
  }
  const controls = createPlayback(ideal, undefined, { draw }, scheduler);
  controls.toggle();
  for (const now of [16, 32, 48, 64]) tick(now);
  controls.pause();
  tick(80);
  assert.deepEqual(painted, [0, 0.016, 0.032, 0.048, 0.064]);
  assert.equal(queue.size, 0);
});

test("switching traces preserves playback, clamps shorter traces and pauses on a fault", () => {
  const { controls: c, drawn, frames, traces } = playback({ ...ideal, motor }, 0.15);
  c.toggle();
  c.select(c.motor);
  assert.deepEqual(drawn.at(-1), [0.15, true]);
  assert.equal(frames.size, 1);
  c.select(c.ideal);
  c.seek(0.9);
  c.toggle();
  c.select(c.motor);
  assert.deepEqual(drawn.at(-1), [0.7, false]);
  assert.equal(frames.size, 0);
  c.toggle();
  assert.equal(c.select(c.tests[0]), fault.marks[0]);
  assert.deepEqual(drawn.at(-1), [0.45, false]);
  assert.equal(frames.size, 0);
  assert.deepEqual(traces, [c.motor, c.ideal, c.motor, c.tests[0]]);
});
