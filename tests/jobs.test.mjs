import assert from "node:assert/strict";
import test from "node:test";
import { createJobs } from "../src/mango/web/jobs.js";

const event = (sequence, state, job = "a") => ({ job, sequence, state });
const command = { route: "jobs", token: "local", payload: { prompt: "Draw" } };
const settled = () => new Promise(resolve => setImmediate(resolve));

function workspace(options = {}) {
  const streams = [], shown = [];
  const jobs = createJobs({
    read: path => path === "jobs/session" ? { job: "a" } : event(2, "running"),
    connected() {},
    progress: update => shown.push(update.state),
    finish: update => shown.push(update.state),
    disconnect: () => shown.push("offline"),
    events(path) {
      const source = {
        path, closed: false,
        close() { this.closed = true; },
        emit(data) { this.onmessage({ data: JSON.stringify(data) }); },
      };
      streams.push(source);
      return source;
    },
    ...options,
  });
  return { jobs, streams, shown };
}

test("follow the snapshot once and detach before the terminal session arrives", async () => {
  const { jobs, streams, shown } = workspace();
  await jobs.connect();
  const [source] = streams;
  assert.equal(source.path, "jobs/a/events?after=2");
  source.emit(event(2, "queued"));
  source.emit(event(3, "completed", "other"));
  source.emit(event(3, "stopping"));
  source.emit(event(4, "interrupted"));
  assert.equal(source.closed, true);
  source.emit(event(5, "completed"));
  source.onerror();
  await settled();
  assert.deepEqual(shown, ["running", "stopping", "interrupted"]);
});

test("a late status for the same job cannot replace a resumed stream", async () => {
  let resolve;
  const first = new Promise(done => { resolve = done; });
  let reads = 0;
  const { jobs, streams, shown } = workspace({
    read: path => path === "jobs/session" ? { job: "a" } : ++reads === 1 ? first : event(6, "running"),
  });
  const opening = jobs.connect();
  await settled();
  await jobs.connect();
  resolve(event(4, "interrupted"));
  await opening;
  assert.deepEqual(shown, ["running"]);
  assert.deepEqual(streams.map(s => s.path), ["jobs/a/events?after=6"]);
});

test("a new revision in another tab supersedes an older terminal event", async () => {
  let current = "a";
  const { jobs, streams, shown } = workspace({
    read: path => path === "jobs/session" ? { job: current } : event(1, "running", current),
  });
  await jobs.connect();
  current = "b";
  streams[0].emit(event(2, "failed"));
  await settled();
  assert.deepEqual(shown, ["running", "running"]);
  assert.equal(jobs.job, "b");
  assert.equal(streams[1].path, "jobs/b/events?after=1");
});

test("a terminal snapshot opens the recorded result without subscribing", async () => {
  for (const state of ["completed", "failed", "interrupted"]) {
    const { jobs, streams, shown } = workspace({
      read: path => path === "jobs/session" ? { job: "a" } : event(5, state),
    });
    await jobs.connect();
    assert.deepEqual(shown, [state]);
    assert.equal(streams.length, 0);
  }
});

test("retry a lost submission with its request ID, reconnect after acceptance", async () => {
  const posts = [];
  const { jobs, shown } = workspace({
    post: (path, options) => {
      posts.push([path, options.headers["X-Mango-Token"], JSON.parse(options.body)]);
      if (posts.length === 1) throw new Error("response lost");
      return Response.json({ job: "a" });
    },
    read() { throw new Error("status lost"); },
  });
  let retry;
  await jobs.submit(command, {
    retry(resend) { retry = resend; shown.push("retry"); },
    accepted() { shown.push("accepted"); },
  });
  await retry();
  await retry(); // The old action can no longer submit a command.
  assert.equal(posts.length, 2);
  assert.deepEqual(posts[0].slice(0, 2), ["jobs", "local"]);
  assert.equal(posts[0][2].prompt, "Draw");
  assert.ok(posts[0][2].request);
  assert.deepEqual(posts[1], posts[0]);
  assert.deepEqual(shown, ["retry", "accepted", "offline"]);
});

test("a rejected part swap preserves the server reason and starts no stream", async () => {
  const { jobs, streams, shown } = workspace({
    post: () => Response.json({ reason: "blocked" }, { status: 409 }),
  });
  await jobs.submit(command, { rejected: (...args) => shown.push(args) });
  assert.deepEqual(shown, [[409, "blocked"]]);
  assert.equal(streams.length, 0);
});

test("a delayed failure cannot overwrite a newer connection or reopen a closed stream", async () => {
  let reject;
  const pending = new Promise((_, fail) => { reject = fail; });
  let sessions = 0;
  const { jobs, streams, shown } = workspace({
    read: path => {
      if (path !== "jobs/session") return event(1, "running");
      return ++sessions === 2 ? pending : { job: "a" };
    },
  });
  await jobs.connect();
  streams[0].emit(event(2, "failed"));
  await jobs.connect();
  reject(new Error("old session unavailable"));
  await settled();
  assert.deepEqual(shown, ["running", "running"]);
  assert.equal(streams[1].closed, false);
  streams[1].onerror();
  streams[1].emit(event(3, "completed"));
  await settled();
  assert.deepEqual(shown, ["running", "running", "offline"]);
  assert.equal(streams[1].closed, true);
});
