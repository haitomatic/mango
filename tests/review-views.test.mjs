import assert from "node:assert/strict";
import test from "node:test";
import { checkGroups, historyRows, overview } from "../src/mango/web/review-views.js";
import { simpleReview } from "../src/mango/web/review.js";

test("history interleaves attempts with versions and keeps selection separate from latest", () => {
  const info = {
    history: [{ id: "009", approved: true }, { id: "011", current: true }],
    attempts: [{ id: "010" }, { id: "012" }],
    decision: { run: "010" },
  };
  const original = structuredClone(info);
  assert.deepEqual(historyRows(info), [
    { id: "012", note: "Failed · not reviewable", selected: false },
    { id: "011", note: "Latest", selected: false },
    { id: "010", note: "Failed · not reviewable", selected: true },
    { id: "009", note: "Previous revision · Approved", selected: false },
  ]);
  assert.deepEqual(info, original);
  delete info.attempts;
  assert.equal(historyRows(info).length, 2);
});

test("checks stay in brief order and legacy requirement references remain visible", () => {
  const info = {
    requirements: [{ id: "R2", text: "Fit" }, { id: "R1", text: "Draw" }],
    decision: { checks: [
      { requirement: "R1", status: "pass" },
      { requirement: "retired", status: "fail" },
      { requirement: "R2", status: "manual" },
      { requirement: "R2", status: "fail" },
      { status: "manual" },
    ] },
  };
  const original = structuredClone(info);
  const groups = checkGroups(info);
  assert.deepEqual(groups.map(group => group.title), ["R2 · Fit", "R1 · Draw", "Other checks"]);
  assert.deepEqual(groups.map(group => group.rows.map(row => row.status)), [
    ["fail", "manual"], ["pass"], ["fail", "manual"],
  ]);
  assert.deepEqual(info, original);
});

test("only reviewable versions use the short summary and only Doodle claims a square", () => {
  const info = { decision: { state: "ready", counts: { pass: 1 }, checks: [{ id: "motion_path", status: "pass" }] } };
  assert.equal(simpleReview(info), true);
  assert.match(overview(info, true), /square/);
  assert.match(overview(info, false), /planned path/);
  info.decision.state = "previous";
  assert.equal(simpleReview(info), false);
  info.decision.state = "approved";
  assert.equal(simpleReview(info), true);
  info.decision.counts.fail = 1;
  assert.equal(simpleReview(info), false);
});
