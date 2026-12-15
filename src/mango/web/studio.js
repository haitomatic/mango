import { createComparison } from "./comparison.js";
import { createDriveChanges } from "./component-changes.js";
import { proposal } from "./diagnosis.js";
import { button, get, human, node } from "./elements.js";
import { createInspection } from "./inspection.js";
import { createJobs } from "./jobs.js";
import { createPanels } from "./panels.js";
import { createPartViews } from "./part-views.js";
import { createPlaybackView } from "./playback-view.js";
import { createReviewViews, overview } from "./review-views.js";
import { createReview, simpleReview } from "./review.js";
import { viewport } from "./viewport.js";

/** @typedef {import("./motion.js").Motion} Motion */
/** @typedef {import("./review.js").Row} Row */

const canvas = document.querySelector("canvas");
const view = viewport(canvas, { select: choose, escape });
const review = createReview(read);
let parts = [], views = null;
const doodleParts = {
  deck: "Body",
  controller: "Controller",
  driver: "Motor driver",
  battery: "Battery",
  marker: "Pen",
  skid: "Glide",
  left_motor: "Left motor",
  right_motor: "Right motor",
  left_wheel: "Left wheel",
  right_wheel: "Right wheel",
};
function named(id) {
  if (demo && doodleParts[id]) return doodleParts[id];
  return inspection.part(id)?.name ?? id;
}
function say(text) {
  get("announce").textContent = text;
}

const panels = createPanels({
  get, canvas, context,
  onClose() {
    if (!inspection.active) get("context").textContent = "";
    inspection.highlight();
  },
});
const { start, push, close } = panels;
const inspection = createInspection({ get, canvas, view, panels, named, say });
const playback = createPlaybackView({ view, review, panels, inspection, named, say, read, correctable, tryCorrection });
// On a phone the result sits below the model, so the canvas ends where the sheet starts.
new ResizeObserver(() => document.body.style.setProperty("--result", get("result").offsetHeight + "px")).observe(
  get("result"),
);

/** @returns {boolean} true when Escape did something */
function escape() {
  if (playback.active) return playback.stop(), true;
  if (trialActive) return choose(null), true;
  return inspection.escape();
}
document.addEventListener("keydown", (e) => {
  if (document.querySelector("dialog[open]")) return;
  if (e.key === "Escape" && e.target !== canvas && escape()) e.preventDefault();
});

function context() {
  const finding = review.info?.decision.finding;
  get("context").textContent = finding && !simpleReview(review.info) ? finding.title : "";
}

function choose(id) {
  if (playback.active) return;
  if (!trialActive) return inspection.select(id);
  if (demo) {
    view.highlight(id ? [id] : []);
    get("part-name").textContent = id ? named(id) : "";
  }
}

// Rebuild the review and part panels together when a version or its evidence changes.
function result() {
  composer?.showComparison();
  const scope = { review, parts, named, panels, read, switchRun, busy: () => trialActive, drive };
  views = createReviewViews({
    ...scope, demo, refresh, highlight: view.highlight, inspect: inspection.enter, correctable, correct,
    play: (event, when) => playback.play(event, scope.parts, when),
  });
  inspection.bind(parts, createPartViews({
    ...scope, inspection, composer, comparePart, evidenceList: views.evidenceList,
  }));
  views.result({ ...drive.resultActions(), answered: composer?.answered(review.run) });
}

// Leaving a panel while its proposed correction loads cancels that action.
async function correct(event, row, part) {
  const from = event.currentTarget, current = review.info;
  const words = await proposalFor(row);
  if (current === review.info && from.isConnected && !from.closest("[hidden]")) tryCorrection(row.id, part, words);
}

// The newest run failed for the request still open, so one of its failures can be answered by a
// correction aimed at a part it names. Returns that part, or null. The service checks all of it again.
/** @param {string[]} ids */
function correctable(ids) {
  if (trialActive || !composer?.correctable() || !review.info?.attempt || review.info.attempts?.[0]?.attempt !== review.info.attempt)
    return null;
  if (review.runs.some((row) => Number(row.id) > Number(review.run))) return null;
  return ids.find(id => inspection.part(id)) ?? null;
}
/**
 * The proposal for a failed row, from the replay's recorded failure when the run has one.
 * @param {Row} row @returns {Promise<string>}
 */
async function proposalFor(row) {
  if (review.info.motion && row.at_s != null) {
    try {
      /** @type {Motion} */
      const record = await read(review.run + "/motion");
      const mark = record.available ? record.marks.find((m) => m.check === row.id && m.failure) : null;
      if (mark) return proposal(row.id, mark.failure, named);
    } catch {
      // The check's own detail still makes a proposal.
    }
  }
  return proposal(row.id, null, named, row);
}
function tryCorrection(check, part, words) {
  if (trialActive || !composer?.correctable()) return say("The request is already being corrected.");
  if (playback.active) playback.stop(false);
  if (inspection.active) inspection.leave();
  if (panels.open) close();
  composer.correct({ attempt: review.info.attempt, check, part, name: named(part), label: human(check), proposal: words });
  say(`Correcting ${human(check)} for ${named(part)}. Edit the request, then choose Correct.`);
}

async function read(route) {
  const res = await fetch(route);
  if (!res.ok) throw new Error("Artifact missing or changed. Rebuild and reopen Studio.");
  return res.json();
}
function switchRun(id) {
  composer?.clear();
  // Versions of one robot share the camera, so a change stays where the reviewer was looking.
  if (review.info && canvas.style.visibility === "visible" && !previewCamera) previewCamera = inspection.camera();
  return load(id);
}
async function load(id) {
  const message = get("message");
  // A run opened from the result card or the demo keeps keyboard focus on the new result's actions.
  const fromDemo = message.contains(document.activeElement) || get("actions").contains(document.activeElement);
  message.hidden = false;
  message.textContent = "Reading assembly…";
  canvas.style.visibility = "hidden";
  get("empty").hidden = true;
  playback.stop(false);
  const keepHistory = panels.key === "history";
  const keepOpener = panels.opener;
  inspection.clear();
  views = null;
  get("result").hidden = true;
  parts = [];
  try {
    const opened = await review.open(id);
    if (!opened) return;
    const { info: summary, model } = opened;
    parts = view.load(model ?? { size: [1, 1, 1], meshes: [] });
    if (previewCamera) {
      view.restore(previewCamera);
      previewCamera = null;
    }
    const name = model?.name ?? summary.name ?? "Assembly";
    get("name").textContent = name;
    document.title = name + " · Mango Studio";
    result();
    canvas.style.visibility = model ? "visible" : "hidden";
    get("empty").hidden = Boolean(model);
    message.hidden = true;
    if (fromDemo) get("actions").querySelector("button")?.focus({ preventScroll: true });
    say(simpleReview(review.info) ? overview(review.info, demo) : review.info.decision.headline);
    if (keepHistory) {
      start(views.reviewView(), keepOpener);
      push(views.historyView());
    }
  } catch (error) {
    message.textContent = error.message;
  }
}
// Returning to the tab rechecks the open run: the design may have been edited or rebuilt meanwhile.
async function refresh() {
  if (!review.info) return;
  try {
    const outcome = await review.refresh();
    if (!outcome) return;
    if (outcome === "reload") return switchRun(review.run);
    get("message").hidden = true;
    if (outcome === "same") return;
    playback.stop();
    const historyOpen = panels.key === "history";

    // Panel renderers capture evidence. Recreate them before presenting changed results.
    const focused = document.activeElement?.getAttribute("data-action");
    result();
    if (inspection.active) {
      context();
      inspection.refresh();
    } else if (panels.open) {
      start(views.reviewView(), get("actions").querySelector("[data-action=review]"));
      if (historyOpen) push(views.historyView());
    } else if (focused) {
      const actions = get("actions");
      const target = actions.querySelector(`[data-action="${focused}"]`) || actions.querySelector("button");
      /** @type {HTMLElement|null} */ (target)?.focus();
    }
    say(simpleReview(review.info) ? overview(review.info, demo) : review.info.decision.headline);
  } catch (error) {
    playback.stop(false);
    inspection.clear();
    views = null;
    parts = [];
    canvas.style.visibility = "hidden";
    get("empty").hidden = true;
    get("result").hidden = true;
    get("message").hidden = false;
    get("message").textContent = error.message;
  }
}
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden") playback.pause();
  if (document.visibilityState === "visible") {
    if (trialActive) return;
    if (review.info) refresh();
    else if (!trialActive && !get("message").hidden) load();
  }
});

// A managed demo can exist before its first assembly. Only the server grants write access.
let demo = false;
let trialActive = false;
let token = "";
const jobs = createJobs({
  read, connected: openDemo, progress: showProgress, finish: finishDemo, disconnect: disconnected,
});
const message = get("message");

let previewReady = false;
let previewPending = false;
let previewCamera = null;
get("left").onclick = () => view.orbit(-Math.PI / 6, 0);
get("right").onclick = () => view.orbit(Math.PI / 6, 0);
get("reset-preview").onclick = () => {
  view.reset();
  choose(null);
};

async function preview() {
  if (previewReady) {
    canvas.style.visibility = "visible";
    return;
  }
  if (previewPending) return;
  previewPending = true;
  try {
    const model = await read("doodle.json");
    if (!trialActive || drive.pending) return;
    view.load(model);
    previewReady = true;
    get("intro").hidden = false;
    canvas.style.visibility = "visible";
  } catch {
    // An older server may still be serving the new client. Keep the build available.
    say("Reopen Studio to enable the 3D preview.");
  } finally {
    previewPending = false;
  }
}

function card(title, label = "", action = null, note = "") {
  const restore = message.contains(document.activeElement);
  document.body.dataset.trial = label === "Stop" ? "working" : "idle";
  message.replaceChildren();
  const heading = node("h1", title, message);
  if (note) node("p", note, message, "note");
  if (label) {
    const next = button(label, message, action, label === "Stop" ? "stop" : "primary");
    if (restore) next.focus({ preventScroll: true });
  } else if (restore) {
    heading.tabIndex = -1;
    heading.focus({ preventScroll: true });
  }
}

function disconnected() {
  card("Studio disconnected", "Reconnect", connect);
}

const comparePart = createComparison(read);
const drive = createDriveChanges({
  review, panels, read, switchRun, comparePart, say, busy: () => trialActive,
  submit(payload) {
    if (inspection.active) inspection.leave();
    else if (panels.open) close();
    trialActive = true;
    get("result").hidden = true;
    message.hidden = false;
    card(drive.pending.title, "", null, drive.kept(""));
    return submitJob("jobs", payload);
  },
});

function submitJob(route, payload = {}) {
  const control = message.querySelector("button");
  if (control?.getAttribute("aria-disabled") === "true") return;
  return jobs.submit({ route, token, payload }, {
    sending: () => message.querySelector("button")?.setAttribute("aria-disabled", "true"),
    retry: resend => card("Connection interrupted", "Retry", resend),
    rejected(status, reason) {
      if (status !== 409) return disconnected();
      if (!payload.base) return connect();
      drive.cancel();
      const [title, note] = {
        inputs: ["Project files changed", "Your edits are safe. Start a fresh example to change parts."],
        model: ["Driver model unavailable", "Check the local driver files before starting a fresh example."],
        blocked: ["Part doesn’t fit", "Open the part again to see which check failed."],
        stale: ["Design changed", "Refresh to open the newest version."],
      }[reason] ?? ["Change unavailable", "Refresh to check the current design."];
      card(title, "Refresh", () => location.reload(), note);
    },
  });
}

function showProgress(update) {
  if (!drive.pending) preview();
  if (update.state === "stopping") return card("Stopping Doodle…");
  const stop = () => submitJob("jobs/" + update.job + "/stop");
  if (drive.pending) return card(drive.pending.title, "Stop", stop, drive.kept(update.message));
  card(update.stage === "cad" ? "Building Doodle" : "Getting ready", "Stop", stop);
}

async function finishDemo(update, session, active) {
  const rebuilding = Boolean(drive.pending);
  const change = drive.finish(update, session);
  if (update.state === "interrupted") {
    if (!drive.pending) preview();
    return card("Build stopped", "Resume", () => submitJob("jobs/" + update.job + "/resume"));
  }
  let id = update.run;
  if (update.state === "failed") {
    card("Doodle couldn’t finish");
    if (change) {
      trialActive = false;
      id = change.run;
      if (!id && change.undo) return card("Doodle couldn’t finish", "Undo change", () => drive.undo(change));
      if (!id) return card("Doodle couldn’t finish", "Back to the robot", () => switchRun(change.base.split("-")[0]));
    } else {
      const [failed] = await read("attempts");
      if (!active() || !failed || Number(failed.id) <= Number(review.run || 0)) return;
      id = failed.id;
    }
  } else if (previewReady || rebuilding) {
    previewCamera = view.save();
  }
  trialActive = false;
  get("intro").hidden = true;
  delete document.body.dataset.trial;
  return switchRun(id);
}

function connect() {
  demo = true;
  trialActive = true;
  document.body.dataset.trial = "true";
  canvas.style.visibility = "hidden";
  get("name").textContent = "Doodle";
  return jobs.connect();
}

async function openDemo(session, active) {
  token = session.token;
  drive.restore(session);
  if (drive.pending) {
    // Reopened during a part change. Keep the original run on screen.
    try {
      const model = await read(drive.pending.run + "/model");
      if (!active()) return;
      parts = view.load(model);
      canvas.style.visibility = "visible";
    } catch {
      if (active()) drive.previewUnavailable();
    }
  }
  if (session.job) return;
  preview();
  card(drive.available ? "Doodle with drive motors" : "Meet Doodle",
    drive.available ? "Build drive" : "Try Doodle", () => submitJob("jobs"));
}

let composer;
async function startWorkspace() {
  const mode = document.documentElement.dataset.workspace;
  if (mode === "design") {
    const { design } = await import("./composer.js");
    composer = design({
      choose,
      compare: comparePart,
      highlight: id => view.highlight(id ? [id] : []),
      current: () => review.info,
      openRun: switchRun,
      setBusy(busy) {
        trialActive = busy;
        document.body.toggleAttribute("data-building", busy);
      },
    });
    return composer.start();
  }
  if (mode === "example") {
    const back = document.createElement("a");
    back.id = "back-design";
    back.href = "../";
    back.textContent = "Back to design";
    document.querySelector("header").append(back);
    return connect();
  }
  if (mode === "doodle") return connect();
  // Already-running trial servers serve new assets without the workspace attribute.
  if (!mode) {
    try {
      if (!(await read("runs")).length) return connect();
    } catch {
      return disconnected();
    }
  }
  load();
}
startWorkspace();
