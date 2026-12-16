import { driverView, motorView, offerChange, partRequests, renderPartSearch } from "./drive.js";
import { simpleReview } from "./review.js";

/** @typedef {{job:string, operation:string, part:string, from:string, to:string, base:string,
 *   run:string|null, status:string, undo:string|null}} Change */
/** @param {{operation:string, part:string, to:string}} change */
function changed(change) {
  const what = change.part === "driver" ? "Driver" : "Motors";
  return what + (change.operation === "undo" ? " back to Pololu " : " changed to Pololu ") + change.to;
}
/** @param {{operation:string, part:string, to:string, base:string}} change */
function rebuilding(change) {
  const what = change.part === "driver" ? "driver" : "both motors";
  return {
    title: (change.operation === "undo" ? "Changing " + what + " back to Pololu " : "Changing " + what + " to Pololu ")
      + change.to,
    run: change.base.split("-")[0],
  };
}
// A managed Doodle session owns the drive catalog and one reversible change.
// Job submission and progress presentation stay with the workspace.
export function createDriveChanges({ review, panels, read, switchRun, comparePart, say, busy, submit }) {
  let motors = [], drivers = [], pending = null;
  /** @type {Change|null} */
  let last = null;

  function restore(session) {
    motors = session.motors ?? [];
    drivers = session.drivers ?? [];
    last = session.change ?? null;
    pending = session.job && session.pending ? rebuilding(session.pending) : null;
  }

  function finish(update, session) {
    last = session.change ?? null;
    if (update.state !== "interrupted") pending = null;
    if (update.state === "failed" && last?.job === update.job && last.status === "failed") return last;
    return null;
  }

  function kept(stage) {
    const run = pending?.run ? "Run " + pending.run + " stays on screen until the new version is ready." : "";
    return [stage && stage + ".", run].filter(Boolean).join(" ");
  }

  function canChangeMotors() {
    const info = review.info;
    return Boolean(!busy() && !pending && info?.drive && simpleReview(info)
      && motors.some(m => m.number === info.drive.number));
  }

  function canChangeDriver() {
    return canChangeMotors() && drivers.some(board => board.number === review.info.drive.driver);
  }

  function change(number, summary, part = "motor") {
    if (summary !== review.info || !summary?.candidate || !canChangeMotors()) return;
    if (part === "driver" && !canChangeDriver()) return;
    const catalog = part === "driver" ? drivers : motors;
    const installed = part === "driver" ? summary.drive.driver : summary.drive.number;
    if (number === installed || !catalog.some(item => item.number === number)) return;
    const base = summary.candidate;
    pending = rebuilding({ operation: "revise", part, to: number, base });
    return submit({ [part]: number, base });
  }

  function undo(record) {
    if (busy() || pending || !record?.undo || record !== last) return;
    // A failed rebuild can have no run. In that case the service still gives
    // the exact candidate to restore, even after Studio has been reopened.
    if (record.run && !matchesRun(record)) return;
    pending = rebuilding({ operation: "undo", part: record.part, to: record.from, base: record.undo });
    return submit({ undo: record.job, base: record.undo });
  }

  function propose(part, number) {
    return read("jobs/proposal/" + part + "/" + encodeURIComponent(number)).catch(() => null);
  }

  function picker(part, previous = null, preferred = "") {
    const check = number => propose(part, number);
    return part === "driver"
      ? driverView(review.info, drivers, change, comparePart, previous, check, preferred)
      : motorView(review.info, motors, change, previous, check, preferred);
  }

  function open(part, preferred = "") {
    if (part === "driver" ? canChangeDriver() : canChangeMotors()) panels.push(picker(part, null, preferred));
  }

  function offer(parent, part) {
    const catalog = part === "driver" ? drivers : motors;
    offerChange(parent, review.info, part, catalog, n => propose(part, n), change, switchRun);
  }

  function matchesRun(record) {
    if (!record?.run || record !== last || review.run !== record.run) return false;
    // For a failed change, the undo candidate is the earlier version.
    return record.status !== "completed" || !record.undo || review.info?.candidate === record.undo;
  }

  async function compare(record, from) {
    const current = review.info;
    if (!matchesRun(record) || busy() || pending) return;
    try {
      const before = await read(record.base.split("-")[0] + "/summary");
      if (current !== review.info || !matchesRun(record) || busy() || pending) return;
      const key = record.part === "driver" ? "driver" : "number";
      if (before.candidate !== record.base || before.drive?.[key] !== record.from || current.drive?.[key] !== record.to)
        throw new Error("Part record changed");
      panels.start(picker(record.part, before), from);
    } catch {
      if (current === review.info && record === last && !busy()) say("The earlier version is unavailable.");
    }
  }

  function resultActions() {
    const record = last;
    if (!matchesRun(record)) return {};
    return {
      change: record.status === "completed"
        ? { title: changed(record), compare: from => compare(record, from) } : null,
      undo: record.undo ? { action: () => undo(record), from: record.from } : null,
    };
  }

  function partSearch(body) {
    const summary = review.info;
    renderPartSearch(body, summary.drive, motors, canChangeDriver() ? drivers : [], ({ part, number }) => {
      if (summary === review.info) open(part, number);
    });
  }

  return {
    restore, finish, kept, resultActions, undo, canChangeMotors, canChangeDriver, partSearch, offer,
    openDriver: () => open("driver"),
    openMotors: () => open("motor"),
    cancel() { pending = null; },
    previewUnavailable() { if (pending) pending.run = ""; },
    get available() { return motors.length > 0; },
    get pending() { return pending; },
  };
}

// Prompt designs can have several driver slots. Both the written request and
// the 3D picker must resolve to the same slot before a swap can be submitted.
export function createBoardChanges({ current, enabled, read, submit }) {
  let boards = [], slots = new Map(), undoJob = null;

  function restore(session) {
    boards = session.drivers ?? [];
    slots = new Map(Object.entries(session.slots ?? {}));
    undoJob = session.undoBoard;
  }

  function editable(summary) {
    return enabled() && summary?.candidate && current() === summary && simpleReview(summary);
  }

  function alternatives(id, prompt) {
    const driver = slots.get(id);
    if (!driver) return [];
    return partRequests(prompt, { driver }, [], boards).filter(choice => choice.number !== driver);
  }

  function matches(prompt, focus) {
    const summary = current();
    if (!editable(summary) || (focus && focus.base !== summary.candidate)) return [];
    const ids = focus ? [focus.id] : [...slots.keys()];
    return ids.filter(id => alternatives(id, prompt).length);
  }

  function consumesDraft(payload, prompt) {
    if (payload.undo) return false;
    if (!payload.board) return true;
    return alternatives(payload.part, prompt).some(choice => choice.number === payload.board);
  }

  function board(id) {
    const summary = current();
    if (!slots.has(id) || !editable(summary)) return null;
    const installed = slots.get(id);
    const catalog = boards;
    return {
      offer(parent, open, beforeSwap) {
        const proposal = number => read("jobs/board/" + encodeURIComponent(id) + "/" + number).catch(() => null);
        offerChange(parent, summary, "driver", catalog, proposal, n => swap(n, beforeSwap), open, installed);
      },
      swap,
    };

    function swap(number, beforeSwap) {
      if (!editable(summary) || catalog !== boards || installed !== slots.get(id)) return;
      if (installed === number || !catalog.some(board => board.number === number)) return;
      beforeSwap?.();
      return submit({ part: id, board: number, base: summary.candidate });
    }
  }

  function undoAction() {
    const summary = current(), job = undoJob;
    if (!job || !editable(summary)) return null;
    return () => {
      if (job === undoJob && editable(summary)) return submit({ undo: job, base: summary.candidate });
    };
  }

  return { restore, board, matches, consumesDraft, undoAction };
}
