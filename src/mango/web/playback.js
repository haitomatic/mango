import { locate, same } from "./motion.js";

// Keep the transport independent of the viewport. Only a saved trace supplies time,
// including failures between samples and runs whose motor model ends early.
export function createPlayback(ideal, when, { draw, onTrace }, scheduler = window) {
  const motor = ideal.motor ? { ...ideal, ...ideal.motor } : null;
  const tests = (motor?.tests ?? []).map(test => ({ ...ideal, ...test }));
  let record = ideal;
  if (when == null) {
    record = motor ?? ideal;
    record = [record, ...tests].find(r => r.marks[0]?.diagnosis && r.marks[0].kind === "failure") ?? record;
  }
  const opening = record.marks.find(m => m.kind === "failure" &&
    (when == null ? m.diagnosis : same(m.at_s, when)));
  let time = opening?.at_s ?? 0;
  let frame = null;
  let last = 0;

  function stop() {
    if (frame !== null) scheduler.cancelAnimationFrame(frame);
    frame = null;
  }

  function seek(seconds) {
    stop();
    time = Math.min(record.duration_s, Math.max(0, seconds));
    draw(time, false);
  }

  function pause() {
    if (frame !== null) seek(time);
  }

  function advance() {
    // The viewport batches draws on the next animation frame. Queue its paint
    // first so the next clock tick can't overwrite a pose that hasn't drawn yet.
    draw(time, true);
    const id = scheduler.requestAnimationFrame(now => {
      if (frame !== id) return;
      // Do not skip a long section of the path after a stalled frame.
      time += Math.max(0, Math.min(0.25, (now - last) / 1000));
      last = now;
      if (time >= record.duration_s) return seek(record.duration_s);
      advance();
    });
    frame = id;
  }

  function toggle() {
    if (frame !== null) return pause();
    if (time >= record.duration_s) time = 0;
    last = scheduler.performance.now();
    advance();
  }

  // Switching recordings preserves elapsed time unless the user is visiting a diagnosis.
  function select(next) {
    if (next !== record) {
      record = next;
      onTrace(record);
    }
    const mark = record.marks[0];
    if (mark?.diagnosis) {
      seek(mark.at_s);
      return mark;
    }
    if (time >= record.duration_s) seek(record.duration_s);
    else draw(time, frame !== null);
  }

  function key(name, shift) {
    const forward = ["ArrowRight", "ArrowUp", "PageUp", "End"].includes(name);
    if (!forward && !["ArrowLeft", "ArrowDown", "PageDown", "Home"].includes(name)) return false;
    const end = record.duration_s;
    if (name === "Home" || name === "End") seek(forward ? end : 0);
    else if (name.startsWith("Page")) {
      const marks = record.marks;
      const next = forward ? marks.find(m => m.at_s > time + 1e-9) : marks.findLast(m => m.at_s < time - 1e-9);
      seek(next?.at_s ?? (forward ? end : 0));
    } else if (shift) {
      const times = record.trace.time_s;
      // Repeated 0.1 s steps can land just to either side of the same sample.
      let index = locate(times, time);
      if (same(times[index + 1], time)) index++;
      const previous = same(times[index], time) ? index - 1 : index;
      seek(forward ? times[index + 1] ?? end : times[previous] ?? 0);
    } else seek(time + (forward ? 0.1 : -0.1));
    return true;
  }

  return {
    ideal, motor, tests, opening, select, toggle, pause, stop, seek, key,
    get record() { return record; },
    get time() { return time; },
  };
}
