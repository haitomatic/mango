import { measured, proposal } from "./diagnosis.js";
import { button, get, human, node } from "./elements.js";
import { at, outline, poses, same, sample, scene, tracked } from "./motion.js";
import { createPlayback } from "./playback.js";

/** @typedef {import("./motion.js").Motion} Motion */
/** @typedef {import("./motion.js").Moment} Moment */

// Motion playback replays the saved trace: the server has checked it against this run's files.
// Nothing is simulated, rebuilt or written. Parts move only when the saved joints reproduce the
// recorded tool position, and only in a preview that records its origin; otherwise paths only.
const INK = [39, 40, 36],
  TRACE = [200, 110, 0],
  WALL = [102, 101, 94],
  FAIL = [168, 50, 31];
const clock = (s) => s.toFixed(2) + " s";
const mm = (n) => n.toFixed(2);
function moment(m) {
  if (m.diagnosis) return m.kind === "test" ? "Fault test" : "Check failed";
  if (m.kind === "failure") return human(m.check) + " fails" + (m.first ? " first" : "");
  return m.label;
}

// Old previews can show paths without a reliable origin for moving the assembly.
export function motionMode(record, origin) {
  if (!record.available) return { reason: record.reason || "This run has no saved motion." };
  const trace = record.trace;
  const drives = trace.x_mm.some((x, i) => x !== trace.x_mm[0] || trace.y_mm[i] !== trace.y_mm[0]);
  const showParts = Boolean(origin) && record.placement.status !== "mismatch";
  if (!showParts && !record.tool && !drives)
    return { reason: "This run’s 3D preview predates motion playback. Rebuild to replay it." };
  return { showParts, drives };
}

export function createPlaybackView({ view, review, panels, inspection, named, say, read, correctable, tryCorrection }) {
  const { push } = panels;
  let playback = null, motionTicket = 0;

  /** @param {Event} e @param {import("./viewport.js").Part[]} parts
   * @param {number} [when] seconds to open at, such as a check's first failure */
  async function play(e, parts, when) {
    const from = /** @type {HTMLElement} */ (e.currentTarget);
    const ticket = ++motionTicket, current = review.info;
    say("Reading the saved motion…");
    /** @type {Motion} */
    let record;
    try {
      record = await read(review.run + "/motion");
    } catch (error) {
      record = /** @type {Motion} */ ({ available: false, reason: error.message });
    }
    if (ticket !== motionTicket || current !== review.info || !review.info || !from.isConnected || from.closest("[hidden]")) return;
    const { showParts, drives, reason } = motionMode(record, review.origin);
    if (reason) {
      say("");
      return push({
        title: "Motion",
        render(body) {
          const block = node("section", "", body, "lead");
          node("h3", "This run’s motion can’t be replayed", block);
          node("p", reason, block);
        },
      });
    }
    enter(record, parts, showParts, drives, when);
  }

  function enter(ideal, parts, showParts, drives, when) {
    const controls = createPlayback(ideal, when, { draw: drawMotion, onTrace: setTrace });
    const { record, opening, motor, tests } = controls;
    const origin = showParts ? review.origin : [0, 0, 0];
    const z = record.tool?.at[2] ?? 0;
    const picker = /** @type {HTMLSelectElement} */ (get("fault-tests"));
    picker.hidden = !tests.length;
    picker.replaceChildren(new Option("Fault tests", ""));
    tests.forEach((test, i) => picker.add(new Option(test.marks[0].label, String(i))));
    playback = {
      controls, parts,
      get record() { return controls.record; },
      origin,
      showParts,
      drives,
      stride: 1,
      requested: (record.target?.path ?? []).map(([x, y]) => [x - origin[0], y - origin[1], z - origin[2]]),
      walls: (record.obstacles ?? []).map((o) => ({ id: o.id, edges: outline(o, origin) })),
      track: [],
      restorePanel: inspection.suspend(),
      camera: view.save(),
      hidden: new Set(parts.filter(m => !m.input.checked)),
      failure: undefined,
    };
    get("motion-source").hidden = !motor;
    setTrace(record);
    document.body.dataset.mode = "motion";
    get("result").hidden = true;
    for (const m of parts) m.input.checked = showParts;
    view.stage(scene(playback, parts));
    // Look down on the floor the path is drawn on. Back restores the earlier camera.
    if (!showParts) view.top();
    else view.orbit(0, Math.max(0, 0.95 - view.save().tilt));

    const legend = get("play-legend");
    legend.replaceChildren();
    const keys = playback.requested.length ? [["dashed", "Requested path"]] : [];
    if (playback.walls.length) keys.push(["wall", playback.walls.length === 1 ? "Obstacle" : "Obstacles"]);
    for (const [css, text] of [...keys, ["solid", "Simulated path"]]) {
      const item = node("span", "", legend);
      node("i", "", item, css);
      item.append(text);
    }
    const note = record.placement.status === "mismatch"
      ? `Paths only: the saved joints miss the recorded tool path by ${mm(record.placement.worst_mm)} mm.`
      : !showParts
        ? "Paths only: this run’s 3D preview predates motion playback. Rebuild to see the parts move."
        : record.placement.status === "unchecked"
          ? "This run records no tool point, so part positions are unchecked."
          : "";
    get("play-note").textContent = note;
    get("play-note").hidden = !note;
    drawMotion(controls.time, false);
    get("playinfo").hidden = get("playbar").hidden = false;
    if (!opening) {
      get("play").focus();
      return say(`Motion ready, ${clock(record.duration_s)}, paused at the start.`);
    }
    get("time").focus(); // Page Up and Page Down then move on to the other marked moments
    if (opening.diagnosis) return say(opening.diagnosis);
    say(`Motion paused where ${human(opening.check)} first fails, at ${opening.at_s.toFixed(3)} s.`);
  }

  // Keep the camera, requested path and playback clock shared between both recordings.
  function setTrace(record) {
    const p = playback;
    const { tests, ideal, motor } = p.controls;
    const picker = /** @type {HTMLSelectElement} */ (get("fault-tests"));
    picker.selectedIndex = tests.indexOf(record) + 1;
    p.stride = Math.max(1, Math.ceil(record.samples / 4000));
    p.joints = (record.channels ?? []).filter(name => name.endsWith("_deg") && name !== "heading_deg");
    p.track = [];
    for (let i = 0; i < record.samples; i += p.stride) p.track.push(tracked(p, at(record, i)));
    get("ideal-motion").setAttribute("aria-pressed", String(record === ideal));
    get("motor-motion").setAttribute("aria-pressed", String(record === motor));
    const slider = /** @type {HTMLInputElement} */ (get("time"));
    slider.max = String(record.duration_s);
    const ticks = get("ticks");
    ticks.replaceChildren();
    for (const m of record.marks) {
      const tick = node("i", "", ticks, m.kind + (m.first ? " first" : ""));
      tick.style.left = (100 * m.at_s) / record.duration_s + "%";
      tick.title = moment(m);
    }
  }

  function selectTrace(next) {
    const controls = playback.controls;
    const mark = controls.select(next);
    if (mark) say(moment(mark) + ". " + mark.diagnosis);
    else say(next === controls.motor ? "Showing the saved motor model." : "Showing ideal motion.");
  }
  get("fault-tests").onchange = e => {
    const picker = /** @type {HTMLSelectElement} */ (e.target);
    const { motor, tests } = playback.controls;
    selectTrace(picker.value ? tests[Number(picker.value)] : motor);
  };
  get("jump-event").onclick = () => {
    selectTrace(playback.record);
    get("time").focus();
  };
  get("ideal-motion").onclick = () => selectTrace(playback.controls.ideal);
  get("motor-motion").onclick = () => selectTrace(playback.controls.motor);

  function drawMotion(time, playing) {
    const p = playback, record = p.record;
    const label = playing ? "Pause" : "Play";
    if (get("play").textContent !== label) get("play").textContent = label;
    const { index, value } = sample(record, time);
    const tool = record.tool;
    const now = tracked(p, value);
    /** @type {import("./viewport.js").Line[]} */
    const lines = [];
    if (p.requested.length) lines.push({ points: p.requested, rgb: INK, width: 1.5, dash: [6, 5] });
    // The obstacle a failure ran into is drawn in the failure colour while that instant is shown.
    const struck = record.marks.find((m) => m.failure?.obstacle && same(m.at_s, time))?.failure?.obstacle;
    for (const wall of p.walls)
      for (const points of wall.edges)
        lines.push(wall.id === struck ? { points, rgb: FAIL, width: 2.5 } : { points, rgb: WALL, width: 1.5 });
    const path = p.track.slice(0, Math.floor(index / p.stride) + 1);
    path.push(now);
    lines.push({ points: path, rgb: TRACE, width: 2.5 });
    view.pose(p.showParts ? poses(p, p.parts, value) : new Map(), { lines, dots: [{ at: now, rgb: TRACE }], moving: playing });

    const times = record.trace.time_s;
    const exact = record.marks.find((m) => same(m.at_s, time));
    const here = exact ?? record.marks.find((m) => !m.diagnosis && Math.abs(m.at_s - time) < ((times[1] ?? 1) - times[0]) / 2);
    failed(exact?.diagnosis || exact?.kind === "failure" ? exact : null);
    get("jump-event").hidden = !record.marks[0]?.diagnosis || Boolean(exact) || playing;
    let status;
    if (tool) {
      status = `${named(tool.part)} at (${mm(value("tool_x_mm"))}, ${mm(value("tool_y_mm"))}) mm`;
      // At a path failure the card below gives the exact distance, so the rounded one is left out.
      if (record.target && exact?.failure?.measure !== "path_error")
        status += ` · ${mm(value("path_error_mm"))} mm from the requested path`;
    } else if (p.drives) {
      status = `Drive centre at (${mm(value("x_mm"))}, ${mm(value("y_mm"))}) mm`;
    } else {
      status = p.joints.map((name) => `${human(name.slice(0, -4))} ${value(name).toFixed(1)}°`).join(" · ");
    }
    const line = get("play-status");
    if (here) {
      line.replaceChildren();
      node("b", moment(here), line).after(" · ");
      line.append(exact?.diagnosis ? (exact.parts?.map(named).join(", ") || exact.label) : status);
    } else if (line.textContent !== status) line.textContent = status;
    const slider = /** @type {HTMLInputElement} */ (get("time"));
    slider.value = String(time);
    const shown = exact?.diagnosis || exact?.kind === "failure" ? time.toFixed(3) + " s" : clock(time); // To the millisecond
    get("clock").textContent = `${shown} / ${clock(record.duration_s)}`;
    if (!playing) {
      const words = exact?.failure ? ". " + measured(exact.failure, named) : "";
      const marked = here ? ", " + moment(here) : "";
      slider.setAttribute("aria-valuetext", `${shown} of ${clock(record.duration_s)}${marked}${words}`);
    }
  }
  // At a failing instant: what failed against its limit, the parts it concerns and how exact the pose is.
  /** @param {Moment|null} mark */
  function failed(mark) {
    const box = get("play-failure"),
      p = playback;
    if (p.failure === mark) return;
    p.failure = mark;
    box.hidden = !mark;
    box.replaceChildren();
    const lit = (mark?.parts ?? mark?.failure?.parts ?? []).filter(id => inspection.part(id));
    view.highlight(lit);
    if (!mark) return;
    if (mark.diagnosis) {
      box.textContent = mark.diagnosis;
      return;
    }
    if (mark.failure) {
      box.append(measured(mark.failure, named));
      const between = !p.record.trace.time_s.some((t) => same(t, mark.at_s));
      const how = "Exact pose at the failing instant" + (between ? ", between two saved samples." : ".");
      node("small", how, box);
      const part = correctable(mark.failure.parts);
      if (part) {
        const words = proposal(mark.check, mark.failure, named);
        button("Try correction", box, () => tryCorrection(mark.check, part, words)).dataset.action = "correct";
      }
    } else {
      box.append(human(mark.check) + " fails here.");
      node("small", "Pose interpolated from the saved samples. Rebuild to record the exact pose and parts.", box);
    }
  }

  function stop(restore = true) {
    motionTicket++;
    const p = playback;
    if (!p) return;
    p.controls.stop();
    playback = null;
    get("play-failure").replaceChildren();
    document.body.dataset.mode = "";
    get("playinfo").hidden = get("playbar").hidden = true;
    view.stage(null);
    for (const m of p.parts) m.input.checked = !p.hidden.has(m);
    view.restore(p.camera);
    inspection.highlight();
    get("result").hidden = false;
    if (!restore) return;
    p.restorePanel();
  }
  get("play").onclick = () => playback.controls.toggle();
  get("stop-motion").onclick = () => stop();
  get("time").oninput = e => playback.controls.seek(Number(/** @type {HTMLInputElement} */ (e.target).value));
  get("time").onkeydown = e => {
    if (playback.controls.key(e.key, e.shiftKey)) e.preventDefault();
  };

  return {
    play, stop,
    pause() { playback?.controls.pause(); },
    get active() { return playback !== null; },
  };
}
