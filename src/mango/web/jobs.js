const terminal = new Set(["completed", "interrupted", "failed"]);

// A workspace has one foreground operation. Stop and resume can reuse a job ID,
// so an older request or stream must also belong to the current operation.
export function createJobs({
  read, connected, progress, finish, disconnect, prepare = null,
  events = path => new EventSource(path), post = fetch,
}) {
  let generation = 0;
  let stream = null;
  let job = null;

  function detach() {
    const previous = stream;
    stream = null;
    previous?.close();
  }

  function begin() {
    const ticket = ++generation;
    detach();
    return () => ticket === generation;
  }

  function lost(active) {
    if (!active()) return;
    detach();
    disconnect();
  }

  async function connect() {
    const active = begin();
    try {
      const session = await read("jobs/session");
      if (!active()) return;
      job = session.job;
      await connected(session, active);
      if (active() && job) await follow(active, session);
    } catch {
      lost(active);
    }
  }

  function submit({ route, token, payload }, handlers) {
    const options = {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Mango-Token": token },
      body: JSON.stringify({ ...payload, request: crypto.randomUUID() }),
    };
    return send(route, options, handlers);
  }

  async function send(route, options, handlers) {
    const active = begin();
    handlers.sending?.();
    let response, data;
    try {
      response = await post(route, options);
      data = response.ok ? await response.json() : await response.json().catch(() => ({}));
    } catch {
      // Only an unconfirmed command may be retried. Reuse the exact request body.
      if (active()) handlers.retry(() => active() && send(route, options, handlers));
      return;
    }
    if (!active()) return;
    if (!response.ok) return handlers.rejected(response.status, data?.reason);
    // Once accepted, recover through the session without submitting another command.
    try {
      job = data.job;
      handlers.accepted?.();
      await follow(active);
    } catch {
      lost(active);
    }
  }

  async function complete(update, active) {
    const session = await read("jobs/session");
    if (!active()) return;
    // A different tab may already have started the next revision.
    if (session.job !== update.job) return connect();
    await finish(update, session, active);
  }

  async function follow(active, session = null) {
    const route = "jobs/" + job;
    const snapshot = await read(route);
    if (!active()) return;
    if (snapshot.job !== job) throw new Error("Unexpected job");
    if (terminal.has(snapshot.state)) return complete(snapshot, active);
    if (prepare) {
      session ??= await read("jobs/session");
      if (!active()) return;
      if (session.job !== job) return connect();
      await prepare(session, active);
      if (!active()) return;
    }
    progress(snapshot);
    let sequence = snapshot.sequence;
    const source = events(route + "/events?after=" + sequence);
    stream = source;
    source.onerror = () => {
      if (source === stream) lost(active);
    };
    source.onmessage = event => {
      if (source !== stream) return;
      try {
        const update = JSON.parse(event.data);
        if (update.job !== job || update.sequence <= sequence) return;
        sequence = update.sequence;
        if (!terminal.has(update.state)) return progress(update);
        // Close before awaiting the reply. The server ends the stream here too.
        detach();
        complete(update, active).catch(() => lost(active));
      } catch {
        lost(active);
      }
    };
  }

  return { connect, submit, get job() { return job; } };
}
