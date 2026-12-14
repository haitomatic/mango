import { matchingMeasurements, referenceTool } from "./reference.js";
import { partRequests } from "./drive.js";
import { viewport } from "./viewport.js";

// A single prompt follows the user from a blank project to each revision.
export async function design({ openRun, current, setBusy, highlight, compare, choose }) {
  const dock = document.createElement("div");
  dock.id = "design";
  dock.innerHTML = `
    <canvas id="starter" hidden tabindex="0" aria-label="Doodle. Drag or use arrow keys to rotate."></canvas>
    <h1>What should we build?</h1>
    <button type="button" id="undo-board" hidden>Undo</button>
    <button type="button" id="compare-change" hidden>Compare</button>
    <details><summary>Conversation</summary><ol></ol></details>
    <button type="button" id="target-part" hidden></button>
    <form>
      <textarea rows="2" required maxlength="3000" aria-label="Robot request"
        placeholder="A two-wheel rover that fits in my hand"></textarea>
      <strong role="status"></strong>
      <button type="submit" class="primary">Create</button>
    </form>
    <button type="button" id="try-doodle" hidden>Try Doodle</button>`;
  document.body.append(dock);
  const form = dock.querySelector("form");
  const input = dock.querySelector("textarea");
  const submit = form.querySelector("button");
  const starter = dock.querySelector("canvas");
  const demo = /** @type {HTMLButtonElement} */ (document.getElementById("try-doodle"));
  const shortcut = document.getElementById("compare-change");
  const undo = document.getElementById("undo-board");
  let boards = [], slots = new Map(), undoJob = null;
  const target = document.getElementById("target-part");
  let focus = null;
  // A recorded failure this correction answers: the failed run, its check and one part it names.
  let answer = null;
  function selectPart(part) {
    focus = part;
    answer = null;
    if (part) save("part", part);
    else save("part", null);
    target.hidden = !part;
    target.textContent = part ? part.name + " ×" : "";
    target.setAttribute("aria-label", part ? "Clear selection of " + part.name : "Clear selection");
    highlight(part?.id);
    showComparison();
    input.focus();
  }
  function aim(next) {
    answer = next;
    if (next) {
      focus = null;
      save("part", null);
    }
    target.hidden = !next;
    target.textContent = next ? next.name + " · " + next.label + " ×" : "";
    target.setAttribute("aria-label", next ? "Stop answering " + next.label + " for " + next.name : "Clear selection");
    highlight(next?.part);
    showComparison();
    input.focus();
  }
  target.onclick = () => (answer ? aim(null) : selectPart(null));
  const status = dock.querySelector("strong");
  const history = dock.querySelector("details");
  const list = dock.querySelector("ol");
  const heading = dock.querySelector("h1");
  const message = document.getElementById("message");
  message.hidden = true;
  document.querySelector("canvas").style.visibility = "hidden";
  let token, stream, action, lastJob, correction;
  let measurements = [];
  const saved = document.createElement("button");
  saved.id = "saved-measurements";
  saved.type = "button";
  saved.hidden = true;
  form.before(saved);
  const reference = referenceTool(input, () => token, item => {
    if (measurements.length >= 8 || input.value.trimEnd().split("\n").includes(item.line)) return false;
    measurements.push(item);
    return true;
  });
  function syncMeasurements() {
    measurements = matchingMeasurements(measurements, input.value);
    save("measurements", measurements.length ? measurements : null);
    saved.hidden = input.hidden || !measurements.length;
    saved.textContent = measurements.length === 1 ? "1 measurement ×" : measurements.length + " measurements ×";
    saved.setAttribute("aria-label", "Remove measurement records and keep draft text");
  }
  saved.onclick = () => {
    measurements = [];
    syncMeasurements();
    input.focus();
  };
  let previewModel;
  let previewCamera;
  let providerAvailable = false;

  async function preview() {
    try {
      previewModel ??= read("doodle.json");
      const model = await previewModel;
      if (demo.hidden) return;
      starter.hidden = false;
      if (!previewCamera) {
        previewCamera = viewport(starter, {
          select: id => previewCamera.highlight(id ? [id] : []),
          escape: () => false,
        });
        previewCamera.load(model);
      }
    } catch {
      starter.hidden = true; // The example can still build without its preview.
    }
  }

  window.addEventListener("pageshow", event => {
    if (event.persisted && demo.disabled) location.reload();
  });
  demo.onclick = async () => {
    if (demo.disabled) return;
    demo.disabled = true;
    submit.disabled = true;
    input.readOnly = true;
    demo.textContent = "Opening Doodle…";
    try {
      const response = await fetch("jobs/example", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Mango-Token": token },
        body: "{}",
      });
      if (!response.ok) throw new Error();
      location.assign("example/");
    } catch {
      demo.disabled = submit.disabled = input.readOnly = false;
      demo.textContent = "Retry Doodle";
    }
  };

  function showComparison() {
    const run = current()?.decision.run;
    const reply = Object.values(replies).find(item => item.run === run && item.part);
    shortcut.hidden = !reply || input.disabled || !!focus || !!answer || !!correction;
    undo.hidden = shortcut.hidden || !undoJob || !["ready", "approved"].includes(current()?.decision.state);
    undo.onclick = () => send("jobs", { undo: undoJob, base: current().candidate });
    shortcut.onclick = reply ? () => compare(reply.part, run, reply.corrects?.run) : null;
  }
  /** @type {Record<string, {run:string, part?:string, corrects?:{run:string, attempt:string, check:string}}>} */
  let replies = {};
  // The list floats over the model and its actions, so it closes like a menu: outside or with Escape.
  // A comparison opened from the list keeps it open for the next step.
  document.addEventListener("pointerdown", event => {
    const target = event.target instanceof Element ? event.target : null;
    const inside = target && (history.contains(target) || target.closest("dialog"));
    if (history.open && !inside) history.open = false;
  }, true);
  history.addEventListener("keydown", event => {
    if (event.key !== "Escape" || !history.open) return;
    event.stopPropagation();
    history.open = false;
    history.querySelector("summary").focus();
  });
  // A reused localhost port may serve another project. Storage is optional in private tabs.
  let workspace;
  function save(name, value) {
    if (!workspace) return;
    const key = "mango:" + workspace + ":" + name;
    try {
      if (value) sessionStorage.setItem(key, JSON.stringify(value));
      else sessionStorage.removeItem(key);
    } catch { /* Keep the live editor usable even when browser storage is blocked. */ }
  }
  function restore(name) {
    try {
      return JSON.parse(sessionStorage.getItem("mango:" + workspace + ":" + name) ?? "null");
    } catch {
      save(name, null);
      return null;
    }
  }
  input.oninput = () => {
    save("draft", input.value);
    syncMeasurements();
  };

  function display(text, label, handler, editing = false) {
    if (editing) history.open = false;
    status.textContent = text;
    status.hidden = editing;
    input.hidden = input.disabled = !editing;
    reference.hidden = !editing;
    syncMeasurements();
    submit.textContent = label;
    submit.disabled = !label;
    submit.hidden = !label;
    action = handler;
    const first = !current() && !lastJob && editing;
    heading.hidden = demo.hidden = !first;
    if (first) preview();
    else starter.hidden = true;
    showComparison();
    document.body.dataset.design = current() ? "model" : "new";
    input.placeholder = current() ? "What would you like to change?" : "A two-wheel rover that fits in my hand";
  }

  function edit() {
    setBusy(false);
    display("", correction ? "Correct" : current() ? "Update" : "Create", () => {
      const prompt = input.value.trim();
      if (!prompt) return input.focus();
      if (!current() && !providerAvailable) {
        status.textContent = "Run mango providers in a terminal, then retry.";
        status.hidden = false;
        submit.textContent = "Retry";
        action = reconnect;
        return;
      }
      if (current()?.decision.state === "previous" && !correction) {
        return display("Editing requires the latest design", "Open latest", reconnect);
      }
      if (current()?.attempt && !correction) {
        // A failed run is evidence only. Changes start from the run that reached review.
        const back = current().decision.actions.find(item => item.id === "reviewable")?.run;
        return back
          ? display("Changes start from run " + back, "Open run " + back, () => openRun(back).then(edit))
          : display("This run failed before review", "Refresh", reconnect);
      }
      const base = current()?.candidate;
      if (correction && answer) {
        const { attempt, check, part } = answer;
        return send("jobs", { prompt, correct: correction, attempt, check, part });
      }
      if (correction) return send("jobs", { prompt, correct: correction });
      // Exact catalog requests preview the same checked choice as selecting the board in 3D.
      if (base && slots.size) {
        const matches = [...slots].filter(([id, driver]) => (!focus || focus.id === id)
          && partRequests(prompt, { driver }, [], boards).some(choice => choice.number !== driver));
        if (matches.length === 1) return choose(matches[0][0]);
        if (matches.length > 1) return display("Select a driver on the model", "Back", edit);
      }
      if (focus) {
        if (base !== focus.base) {
          selectPart(null);
          return display("Select the part again", "Edit", edit);
        }
        return send("jobs", { prompt, base, part: focus.id });
      }
      send("jobs", base ? { prompt, base } : { prompt });
    }, true);
  }

  form.onsubmit = event => {
    event.preventDefault();
    if (!submit.disabled) action?.();
  };
  input.onkeydown = event => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      form.requestSubmit();
    }
  };

  async function read(path) {
    const response = await fetch(path);
    if (!response.ok) throw new Error();
    return response.json();
  }

  async function session() {
    const data = await read("jobs/session");
    if (workspace && workspace !== data.workspace) throw new Error("Workspace changed");
    if (!workspace) {
      workspace = data.workspace;
      const draft = restore("draft");
      if (typeof draft === "string") input.value = draft;
      const records = restore("measurements");
      if (Array.isArray(records)) measurements = records.filter(item => typeof item?.line === "string");
    }
    token = data.token;
    boards = data.drivers ?? [];
    slots = new Map(Object.entries(data.slots ?? {}));
    undoJob = data.undoBoard;
    replies = data.replies ?? {};
    history.hidden = !data.turns.length;
    list.replaceChildren();
    for (const [index, turn] of data.turns.entries()) {
      const item = document.createElement("li");
      item.textContent = turn;
      const reply = data.replies?.[index + 1];
      if (reply) {
        const result = document.createElement("div");
        result.textContent = (index ? "Updated " : "Created ") + reply.name + " · " + reply.run;
        item.append(result);
        if (reply.part) {
          const button = document.createElement("button");
          button.textContent = "Compare";
          // A correction compares with the failed run it answered, not the earlier reviewable one.
          button.onclick = () => compare(reply.part, reply.run, reply.corrects?.run);
          item.append(button);
        }
        if (reply.corrects) {
          const check = reply.corrects.check.replace(/_/g, " ");
          const note = document.createElement("small");
          note.textContent = "Corrects " + check + " from run " + reply.corrects.run;
          result.after(note);
          const evidence = document.createElement("button");
          evidence.textContent = "Open run " + reply.corrects.run;
          evidence.onclick = () => openRun(reply.corrects.run);
          item.append(evidence);
        }
      }
      list.append(item);
    }
    return data;
  }

  function offline() {
    stream?.close();
    display("Connection lost", "Reconnect", reconnect);
  }

  async function send(route, payload = {}, request = crypto.randomUUID()) {
    if (route === "jobs" && payload.prompt && !payload.measurements) {
      const matches = matchingMeasurements(measurements, payload.prompt);
      if (matches.length) payload = {...payload, measurements: matches};
    }
    stream?.close();
    setBusy(true);
    display("Saving…", "", null);
    try {
      const response = await fetch(route, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Mango-Token": token },
        body: JSON.stringify({ request, ...payload }),
      });
      if (response.status === 409) {
        display("This design changed", "Refresh", reconnect);
        return;
      }
      if (response.status === 400 || response.status === 413) {
        display(payload.measurements ? "Check the measurements or remove them and retry." : "Try a shorter request", "Edit", edit);
        return;
      }
      if (!response.ok) throw new Error();
      const { job } = await response.json();
      correction = null;
      if (route === "jobs") {
        history.hidden = false;
        const item = document.createElement("li");
        const named = focus?.name ?? answer?.name;
        item.textContent = payload.undo ? "Restoring driver" : payload.board ? "Changing to Pololu " + payload.board
          : named ? named + " · " + payload.prompt : payload.prompt;
        if (focus) selectPart(null);
        if (answer) aim(null);
        list.append(item);
        if (!payload.undo && !payload.board || payload.board && partRequests(input.value,
          { driver: slots.get(payload.part) }, [], boards).some(choice => choice.number === payload.board)) {
          input.value = "";
          save("draft", null);
          syncMeasurements();
        }
      }
      await follow(job);
    } catch {
      display("Connection lost", "Retry", () => send(route, payload, request));
    }
  }

  async function follow(job, snapshot = null) {
    lastJob = job;
    const route = "jobs/" + job;
    const update = await read(route);
    if (lastJob !== job) return;
    if (update.state === "completed") {
      display("Opening model…", "", null);
      // Read the reply first, so the result can say what this run corrected.
      const data = await session();
      if (data.job !== job) return reconnect();
      await openRun(update.run);
      if (!current()) return display("Model unavailable", "Retry", reconnect);
      edit();
      return;
    }
    const active = snapshot ?? await session();
    if (active.job !== job) return reconnect();
    if (!current()) {
      const runs = await read("runs");
      if (runs.length) await openRun(runs[0].id);
    }
    setBusy(true);
    const show = event => {
      if (event.state === "completed") {
        stream?.close();
        follow(job).catch(offline);
      } else if (event.state === "interrupted") {
        stream?.close();
        session().then(data => {
          if (lastJob !== job) return;
          if (data.job !== job) return reconnect();
          const reason = event.message.startsWith("Provider") ? "Check your sign-in" : "Progress saved";
          display(reason, "Resume", () => send(route + "/resume"));
        }).catch(offline);
      } else if (event.state === "failed") {
        stream?.close();
        session().then(async data => {
          correction = data.turns.length ? job : null;
          // Nothing is building now. The failed run is reviewed like any other, with parts selectable.
          setBusy(false);
          // Show what failed: the newest failed run, when it is newer than the run on screen.
          const [failed] = await read("attempts");
          if (failed && Number(failed.id) > Number(current()?.decision.run ?? 0)) await openRun(failed.id);
          display("Design needs a change", "Edit", edit);
        }).catch(offline);
      } else if (event.state === "stopping") {
        display("Stopping…", "", null);
      } else {
        const stage = { cad: "Building in 3D", repair: "Adjusting the design", requirements: "Planning" };
        display(stage[event.stage] || "Getting started", "Stop", () => send(route + "/stop"));
      }
    };
    show(update);
    if (["failed", "interrupted"].includes(update.state)) return;
    const source = new EventSource(route + "/events?after=" + update.sequence);
    stream = source;
    source.onmessage = event => {
      if (source === stream) show(JSON.parse(event.data));
    };
    source.onerror = () => {
      if (source === stream) offline();
    };
  }

  async function reconnect() {
    stream?.close();
    display("Opening…", "", null);
    try {
      const data = await session();
      correction = null;
      if (data.job) return await follow(data.job, data);
      lastJob = null;
      providerAvailable = !!data.provider;
      edit();
      if (matchMedia("(pointer: fine)").matches) input.focus();
    } catch {
      offline();
    }
  }
  await reconnect();
  const part = restore("part");
  if (part && !input.disabled) {
    if (part.base && part.base === current()?.candidate && typeof part.id === "string" && typeof part.name === "string") {
      selectPart(part);
    } else {
      save("part", null);
      display("Select the part again", "Edit", edit);
    }
  }
  return {
    board(id) {
      if (!slots.has(id) || input.disabled || !["ready", "approved"].includes(current()?.decision.state)) return null;
      return { number: slots.get(id), boards };
    },
    swap(part, board, base) {
      if (current()?.candidate === base && !input.disabled) return send("jobs", { part, board, base });
    },
    showComparison,
    selectPart,
    clear() {
      if (focus) selectPart(null);
      if (answer) aim(null);
    },
    /** The failure a reviewable run corrected, as the session recorded it, or null. */
    answered: number => Object.values(replies).find(reply => reply.run === number)?.corrects ?? null,
    /** The failed request a correction would answer, or null. */
    correctable: () => correction ?? null,
    /** Start a correction aimed at one recorded failure, with a proposed wording to edit. */
    correct(failure) {
      if (!correction) return false;
      edit();
      aim(failure);
      input.value = failure.proposal;
      save("draft", input.value);
      return true;
    },
  };
}
