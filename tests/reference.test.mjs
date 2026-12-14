import assert from "node:assert/strict";
import test from "node:test";
import { calibrate, matchingMeasurements } from "../src/mango/web/reference.js";

const span = [{x: 0, y: .5}, {x: 1, y: .5}];
test("full and partial spans use oriented image pixels", () => {
  assert.deepEqual(calibrate([400, 300], span, 20, "cm"), [200, 150]);
  assert.deepEqual(calibrate([400, 300], [{x:.1, y:.5}, span[1]], 180, "mm"), [200, 150]);
  assert.deepEqual(calibrate([400, 300], [{x:0, y:0}, {x:1, y:1}], 500, "mm"), [400, 300]);
  assert.deepEqual(calibrate([100, 100], span, 2, "in"), [50.8, 50.8]);
});
test("unknown, invalid or coincident measurements stay pending", () => {
  for (const value of ["", "bad", "Infinity", -1, 0]) {
    assert.equal(calibrate([100, 100], span, value, "mm"), null);
  }
  assert.equal(calibrate([100, 100], [span[0], span[0]], 10, "mm"), null);
  assert.equal(calibrate([100, 100], span, 10, "invalid"), null);
});

test("only unchanged, unambiguous draft lines keep their records", () => {
  const item = {line: "Base (image span 75 × 50 mm)."};
  assert.deepEqual(matchingMeasurements([item], "A pen robot\n" + item.line), [item]);
  for (const draft of ["", item.line.replace("75", "90"), item.line + "\n" + item.line]) {
    assert.deepEqual(matchingMeasurements([item], draft), []);
  }
});
