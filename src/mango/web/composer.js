// A single prompt follows the user from a blank project to each revision.
export async function design({ openRun, current, setBusy, highlight, compare }) {
  const dock = document.createElement("div");
  dock.id = "design";
  dock.innerHTML = `
    <h1>What should we build?</h1>
    <details><summary>Conversation</summary><ol></ol></details>
    <button type="button" id="target-part" hidden></button>
    <form>
      <textarea rows="2" required maxlength="3000" aria-label="Robot request"
        placeholder="A two-wheel rover that fits in my hand"></textarea>
      <strong role="status"></strong>
      <button type="submit" class="primary">Create</button>
    </form>`;
  document.body.append(dock);
  const form = dock.querySelector("form");
  const input = dock.querySelector("textarea");
  const submit = form.querySelector("button");
  const target = document.getElementById("target-part");
  let focus = null;
  // A recorded failure this correction answers: the failed run, its check and one part it names.
  let answer = null;
  function selectPart(part) {
    focus = part;
    answer = null;
    if (part) sessionStorage.setItem("mango-part", JSON.stringify(part));
    else sessionStorage.removeItem("mango-part");
    target.hidden = !part;
    target.textContent = part ? part.name + " ×" : "";
    target.setAttribute("aria-label", part ? "Clear selection of " + part.name : "Clear selection");
    highlight(part?.id);
    input.focus();
  }
  function aim(next) {
    answer = next;
    if (next) {
      focus = null;
      sessionStorage.removeItem("mango-part");
    }
    target.hidden = !next;
    target.textContent = next ? next.name + " · " + next.label + " ×" : "";
    target.setAttribute("aria-label", next ? "Stop answering " + next.label + " for " + next.name : "Clear selection");
    highlight(next?.part);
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
  const key = "mango-draft";
  input.value = sessionStorage.getItem(key) || "";
  input.oninput = () => sessionStorage.setItem(key, input.value);

  function display(text, label, handler, editing = false) {
    if (editing) history.open = false;
    status.textContent = text;
    status.hidden = editing;
    input.hidden = input.disabled = !editing;
    submit.textContent = label;
    submit.disabled = !label;
    submit.hidden = !label;
    action = handler;
    heading.hidden = !!current() || !editing;
    document.body.dataset.design = current() ? "model" : "new";
    input.placeholder = current() ? "What would you like to change?" : "A two-wheel rover that fits in my hand";
  }

  function edit() {
    setBusy(false);
    display("", correction ? "Correct" : current() ? "Update" : "Create", () => {
      const prompt = input.value.trim();
      if (!prompt) return input.focus();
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
    token = data.token;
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
        display("Try a shorter request", "Edit", edit);
        return;
      }
      if (!response.ok) throw new Error();
      const { job } = await response.json();
      correction = null;
      if (route === "jobs") {
        history.hidden = false;
        const item = document.createElement("li");
        const named = focus?.name ?? answer?.name;
        item.textContent = named ? named + " · " + payload.prompt : payload.prompt;
        if (focus) selectPart(null);
        if (answer) aim(null);
        list.append(item);
        input.value = "";
        sessionStorage.removeItem(key);
      }
      await follow(job);
    } catch {
      display("Connection lost", "Retry", () => send(route, payload, request));
    }
  }

  async function follow(job) {
    lastJob = job;
    const route = "jobs/" + job;
    const update = await read(route);
    if (lastJob !== job) return;
    if (update.state === "completed") {
      display("Opening model…", "", null);
      await openRun(update.run);
      const data = await session();
      if (data.job !== job) return reconnect();
      if (!current()) return display("Model unavailable", "Retry", reconnect);
      edit();
      return;
    }
    await session();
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
        const reason = event.message.startsWith("Provider") ? "Check your sign-in" : "Paused";
        display(reason, "Resume", () => send(route + "/resume"));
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
      if (data.job) return await follow(data.job);
      if (!data.provider) return display("Sign in to a local provider", "Retry", reconnect);
      edit();
      input.focus();
    } catch {
      offline();
    }
  }
  await reconnect();
  const saved = sessionStorage.getItem("mango-part");
  if (saved && !input.disabled) {
    const part = JSON.parse(saved);
    if (part.base === current()?.candidate) selectPart(part);
    else {
      sessionStorage.removeItem("mango-part");
      display("Select the part again", "Edit", edit);
    }
  }
  return {
    selectPart,
    clear() {
      if (focus) selectPart(null);
      if (answer) aim(null);
    },
    /** The failed request a correction would answer, or null. */
    correctable: () => correction ?? null,
    /** Start a correction aimed at one recorded failure, with a proposed wording to edit. */
    correct(failure) {
      if (!correction) return false;
      edit();
      aim(failure);
      input.value = failure.proposal;
      sessionStorage.setItem(key, input.value);
      return true;
    },
  };
}
