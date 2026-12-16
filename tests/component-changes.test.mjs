import assert from "node:assert/strict";
import test from "node:test";
import { createBoardChanges, createDriveChanges } from "../src/mango/web/component-changes.js";
import { alignComparison } from "../src/mango/web/comparison.js";

const drivers = [
  { number: "2130", step_mm: [12.7, 20.32, 3.375] },
  { number: "2135", step_mm: [10.16, 17.78, 2.816] },
];
function summary(run) {
  return {
    decision: { state: "ready", run, counts: { fail: 0 } }, candidate: run + "-123456abcdef",
    drive: { number: run === "001" ? "5135" : "5133", driver: "2130" }, history: [],
  };
}
const change = {
  part: "motor", job: "swap", operation: "revise", from: "5135", to: "5133", status: "completed",
  base: summary("001").candidate, run: "002", undo: summary("002").candidate,
};
function workspace(read = () => summary("001")) {
  const review = { info: summary("002"), get run() { return this.info.decision.run; } };
  const sent = [], opened = [], messages = [];
  const drive = createDriveChanges({
    review, read, busy: () => false, submit: payload => sent.push(payload),
    panels: { start: view => opened.push(view.title) }, say: text => messages.push(text),
  });
  drive.restore({ motors: [{ number: "5135" }, { number: "5133" }], drivers, change });
  return { drive, review, sent, opened, messages };
}

test("only the matching version can undo a completed change and only once while pending", () => {
  const { drive, review, sent } = workspace();
  assert.ok(drive.canChangeDriver());
  const actions = drive.resultActions();
  review.info = summary("001");
  actions.undo.action();
  assert.deepEqual(drive.resultActions(), {});
  review.info = { ...summary("002"), candidate: "002-replaced" };
  actions.undo.action();
  assert.deepEqual(drive.resultActions(), {});
  assert.deepEqual(sent, []);
  review.info = summary("002");
  drive.resultActions().undo.action();
  drive.resultActions().undo.action();
  assert.deepEqual(sent, [{ undo: "swap", base: change.undo }]);
  assert.equal(drive.pending.run, "002");
  assert.equal(drive.canChangeMotors(), false);
  drive.finish({ state: "interrupted" }, { change });
  assert.equal(drive.pending.run, "002");
  drive.finish({ state: "completed" }, { change: { ...change, operation: "undo", undo: null } });
  assert.equal(drive.pending, null);
  assert.equal(drive.resultActions().undo, null);
});

test("resume keeps the base version and a failed rebuild without a run can undo", () => {
  const { drive, sent } = workspace();
  drive.restore({ job: "swap", pending: change });
  assert.match(drive.kept("Building"), /Run 001/);
  drive.previewUnavailable();
  assert.equal(drive.kept("Building"), "Building.");
  const failed = { ...change, status: "failed", run: null, undo: change.base };
  const outcome = drive.finish({ job: "swap", state: "failed" }, { change: failed });
  drive.undo(outcome);
  assert.deepEqual(sent, [{ undo: "swap", base: change.base }]);
});

test("comparison rejects changed evidence and drops replies for a superseded review", async () => {
  const invalid = workspace(() => ({ ...summary("001"), candidate: "001-other" }));
  await invalid.drive.resultActions().change.compare();
  assert.equal(invalid.opened.length, 0);
  assert.equal(invalid.messages.length, 1);
  const { drive, review, opened } = workspace();
  const late = drive.resultActions().change.compare();
  review.info = summary("002");
  await late;
  assert.deepEqual(opened, []);
  await drive.resultActions().change.compare();
  assert.deepEqual(opened, ["Pololu 5135 → 5133"]);
});

test("prompt swaps respect focus, ambiguity, draft text, active catalog and exact candidate", () => {
  let current = summary("001"), enabled = true;
  const sent = [];
  const boards = createBoardChanges({ current: () => current, enabled: () => enabled, submit: p => sent.push(p) });
  const session = { slots: { left: "2130", right: "2130" }, drivers, undoBoard: "old" };
  boards.restore(session);
  const focus = { id: "right", base: current.candidate };
  assert.deepEqual(boards.matches("smaller board"), ["left", "right"]);
  assert.deepEqual(boards.matches("Pololu 2135", focus), ["right"]);
  assert.deepEqual(boards.matches("2135", { ...focus, base: "other" }), []);
  assert.deepEqual(boards.matches("smaller board under $5", focus), []);
  const left = boards.board("left"), undo = boards.undoAction();
  current = summary("002");
  left.swap("2135");
  undo();
  const right = boards.board("right");
  boards.restore({ ...session, slots: { left: "2130" } });
  right.swap("2135");
  boards.board("left").swap("2130");
  boards.board("left").swap("unknown");
  assert.deepEqual(sent, []);
  boards.board("left").swap("2135");
  assert.deepEqual(sent, [{ part: "left", board: "2135", base: current.candidate }]);
  assert.ok(boards.consumesDraft(sent[0], "smaller board"));
  assert.equal(boards.consumesDraft(sent[0], "later, increase the clearance"), false);
  enabled = false;
  assert.equal(boards.board("left"), null);
  assert.equal(boards.undoAction(), null);
});

test("part comparison uses the same measurement method and centers both meshes without mutating them", () => {
  const model = x => ({
    meshes: [{ id: "base", points: [[x, 0, 0], [x + 2, 2, 2]] }],
    part_bounds_mm: { base: [[x, 0, 0], [x + 4, 2, 2]] },
  });
  const models = [model(10), model(30)];
  const exact = alignComparison(models, "base");
  assert.equal(exact.exact, true);
  assert.deepEqual(exact.aligned[0].points, exact.aligned[1].points);
  assert.deepEqual(exact.aligned[0].points[0], [-2, -1, -1]);
  delete models[1].part_bounds_mm;
  const legacy = alignComparison(models, "base");
  assert.equal(legacy.exact, false);
  assert.deepEqual(legacy.aligned[0].points[0], [-1, -1, -1]);
  assert.deepEqual(models[0].meshes[0].points[0], [10, 0, 0]);
  assert.equal(alignComparison(models, "other"), null);
});
