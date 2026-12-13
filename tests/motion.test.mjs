import assert from "node:assert/strict";
import test from "node:test";
import { poses, sample, scene } from "../src/mango/web/motion.js";

function playback(x) {
  const zero = x.map(() => 0);
  return {
    origin: [0, 0, 0], showParts: true, requested: [], walls: [],
    record: {
      trace: { time_s: x.map((_, i) => i), x_mm: x, y_mm: zero, heading_deg: zero },
      chains: {}, marks: [],
    },
  };
}

test("use the simulator's first failure pose only at the marked instant", () => {
  const { record } = playback([0, 10]);
  record.marks.push({ at_s: 0.5, failure: { sample: { x_mm: 7 } } });
  assert.equal(sample(record, 0.5).value("x_mm"), 7);
  assert.equal(sample(record, 0.6).value("x_mm"), 6);
  assert.equal(sample(record, 1).index, 1);
});

test("a joint rotates independently of parts fixed to the chassis", () => {
  const p = playback([0, 10]);
  p.record.chains.arm = [{ joint: "elbow", axis: [0, 0, 1], origin: [0, 0, 0] }];
  p.record.trace.elbow_deg = [0, 90];
  const result = poses(p, [{ id: "arm" }, { id: "base" }], sample(p.record, 1).value);
  assert.equal(result.get("base")[0], 1);
  assert.equal(result.get("arm")[3], 1);
  assert.equal(result.get("arm")[9], 10);
});

test("large assemblies fit without spreading all sample points as arguments", () => {
  const p = playback(Array.from({ length: 2001 }, (_, i) => i));
  const parts = Array.from({ length: 100 }, (_, id) => ({
    id, low: [-3, -4, 0], high: [3, 4, 0], center: [0, 0, 0],
  }));
  assert.deepEqual(scene(p, parts), { center: [1000, 0, 0], radius: 1005 });
});

test("path-only framing includes the last partial stride, target and obstacles", () => {
  const p = playback([...Array(3001).fill(0), 40]);
  p.showParts = false;
  p.requested = [[-20, 0, 0]];
  p.walls = [{ edges: [[[0, 40, 0]]] }];
  assert.deepEqual(scene(p, []), { center: [10, 20, 0], radius: 1.3 * Math.hypot(30, 20) });
});
