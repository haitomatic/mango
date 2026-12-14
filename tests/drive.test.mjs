import assert from "node:assert/strict";
import test from "node:test";
import { partRequests } from "../src/mango/web/drive.js";

const drive = { number: "5133", driver: "2130" };
const motors = [{ number: "5133", rpm: 720 }, { number: "5135", rpm: 420 }];
const drivers = [
  { number: "2130", step_mm: [12.7, 20.32, 3.375] },
  { number: "2135", step_mm: [10.16, 17.78, 2.816] },
];
const motor = { part: "motor", number: "5135" };
const driver = { part: "driver", number: "2135" };
const find = text => partRequests(text, drive, motors, drivers);

test("a part number, explicit role and size lead to the same board", () => {
  for (const text of ["2135", "Pololu #2135", "Change the motor driver to 2135", "Try a smaller driver!"])
    assert.deepEqual(find(text), [driver]);
  assert.deepEqual(find("Switch to slower motors"), [motor]);
  assert.deepEqual(find("Use faster motors"), []);
  assert.deepEqual(partRequests("smaller board", drive, motors, [...drivers,
    { number: "tall", step_mm: [9, 15, 6] }]), [driver]);
});

test("ambiguous requests retain all alternatives and exclude the current parts", () => {
  assert.deepEqual(find("change a part"), [motor, driver]);
  assert.deepEqual(partRequests("change a part", drive, motors, []), [motor]);
  assert.deepEqual(partRequests("2135", drive, motors, []), []);
});

test("never substitute a different role or silently drop constraints", () => {
  for (const text of ["driver 5135", "motor 2135", "2135 or 5135", "use a smaller driver under $5",
    "don't use 2135", "change just the left motor", "9999", ""]) assert.deepEqual(find(text), []);
});
