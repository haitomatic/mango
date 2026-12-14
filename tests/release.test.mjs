import assert from "node:assert/strict";
import test from "node:test";
import { doodleQuestions, manualChecks, verificationNote } from "../src/mango/web/release.js";

test("approval explains only the checks that ran", () => {
  assert.equal(verificationNote(), "");
  assert.match(verificationNote({result: "pass"}), /checks passed/);
  assert.match(verificationNote({result: "unavailable"}), /needs review/);
  const partial = {result: "partial", firmware: "unavailable"};
  assert.match(verificationNote(partial), /Only the controller logic/);
  assert.match(verificationNote({...partial, plant: "resolved"}), /couldn’t be compiled/);
  assert.match(verificationNote({...partial, firmware: "pass"}), /Motor behavior still needs/);
});

test("Doodle separates incomplete software checks from physical questions", () => {
  const ids = ["controller_verification", "component_drive", "component_driver",
    "electrical_motor_supply", "electrical_system_supply", "electrical_capacity"];
  const checks = ids.map(id => ({id, status: "manual", detail: "See verification/index.json"}));
  checks.push({id: "trace", status: "pass"});
  const summary = {decision: {checks}, verification: {result: "partial"}};
  assert.deepEqual(doodleQuestions(summary), [
    "Do the parts fit and both wheels turn freely?",
    "Can the robot finish the drawing without losing power or overheating?",
  ]);
  assert.equal(manualChecks(summary).length, 5);
  assert.equal(manualChecks({decision: {checks}}).length, 6);
});

test("Power review keeps balance and battery checks readable", () => {
  const ids = ["running_fit", "retention", "trace", "electrical_sweep", "static_balance", "motion_energy"];
  const checks = ids.map(id => ({id, status: "manual", detail: "See energy.json"}));
  const prompts = doodleQuestions({decision: {checks}});
  assert.equal(prompts.length, 4);
  assert.ok(prompts.every(text => text.endsWith("?")));
  assert.ok(prompts.some(text => text.includes("balanced")));
});
