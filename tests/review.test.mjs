import assert from "node:assert/strict";
import test from "node:test";
import { createReview } from "../src/mango/web/review.js";

function summary(run, options = {}) {
  return { decision: { run }, history: [{ id: run }], candidate: run + "-abc", geometry: true, ...options };
}

function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

test("changing versions drops both a late model and a late error", async () => {
  const model = deferred(), stale = deferred();
  const review = createReview(route => ({
    "latest/summary": summary("001"), "001/model": model.promise,
    "002/summary": stale.promise, "003/summary": summary("003"), "003/model": { origin_mm: [1, 2, 3] },
  })[route]);
  const first = review.open();
  await Promise.resolve();
  assert.equal(review.info, null);
  const second = review.open("002");
  const visible = await review.open("003");
  model.resolve({ origin_mm: [0, 0, 0] });
  stale.reject(new Error("superseded"));
  assert.equal(await first, undefined);
  assert.equal(await second, undefined);
  assert.equal(review.info, visible.info);
  assert.deepEqual(review.origin, [1, 2, 3]);
  assert.deepEqual(review.runs, [{ id: "003" }]);
});

test("a failed build before CAD clears the previous geometry without loading a mesh", async () => {
  const routes = [];
  const review = createReview(route => {
    routes.push(route);
    if (route === "001/summary") return summary("001");
    if (route === "001/model") return { origin_mm: [0, 0, 0], part_bounds_mm: { wheel: [] } };
    return summary("002", { geometry: false, candidate: null, attempt: "failed" });
  });
  await review.open("001");
  assert.ok(review.bounds.wheel);
  const failed = await review.open("002");
  assert.equal(failed.model, null);
  assert.equal(review.origin, null);
  assert.equal(review.bounds, null);
  assert.deepEqual(routes, ["001/summary", "001/model", "002/summary"]);
});

test("refresh keeps an unchanged review, updates approval and reloads changed geometry", async () => {
  let info = summary("001");
  const review = createReview(route => route === "001/model" ? {} : structuredClone(info));
  const opened = await review.open();
  assert.equal(await review.refresh(), "same");
  assert.equal(review.info, opened.info);
  info.history[0].approved = true;
  assert.equal(await review.refresh(), "changed");
  assert.equal(review.runs[0].approved, true);
  info.candidate = "001-different";
  assert.equal(await review.refresh(), "reload");
  assert.equal(review.info.candidate, "001-abc");
});

test("a late refresh cannot overwrite a reopened run with the same number", async () => {
  const late = deferred();
  const responses = [summary("001"), {}, late.promise, summary("001"), {}];
  const review = createReview(() => responses.shift());
  await review.open();
  const refresh = review.refresh();
  const reopened = await review.open("001");
  late.reject(new Error("old request"));
  assert.equal(await refresh, undefined);
  assert.equal(review.info, reopened.info);
});

test("failed reads clear the review and retry the selected version", async () => {
  const responses = [summary("012"), {}, null, summary("012", { geometry: false })];
  const review = createReview(route => {
    assert.ok(route.startsWith("012/"));
    const reply = responses.shift();
    if (!reply) throw new Error("missing");
    return reply;
  });
  await review.open("012");
  await assert.rejects(review.refresh(), /missing/);
  assert.equal(review.info, null);
  assert.deepEqual(review.runs, []);
  await review.open();
  assert.equal(review.info.decision.run, "012");
});
