// Both hosts evaluate this function after the read-only Studio page loads.
async profile => {
  window.studyStage = "review";
  let hidden = false;
  const checkVisibility = () => { if (document.hidden) hidden = true; };
  document.addEventListener("visibilitychange", checkVisibility);
  const canvas = document.querySelector("article > canvas");
  const next = () => new Promise(resolve => requestAnimationFrame(resolve));
  const key = (target, key) => target.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));
  const action = () => document.querySelector('#actions [data-action="review"]');
  const deadline = performance.now() + 30000;
  while (!action() || canvas.style.visibility !== "visible") {
    if (performance.now() > deadline) throw new Error("No reviewable scene");
    await next();
  }
  await next();
  const original = window.raster;
  window.studyStage = "orbit";
  const times = [], intervals = [], stages = [];
  let previous, first, shape;
  window.raster = (target, ctx, meshes, camera) => {
    if (target !== canvas) return original(target, ctx, meshes, camera);
    const totals = {};
    const start = performance.now();
    let mark = start;
    function onStage(name) {
      const now = performance.now();
      totals[name] = (totals[name] ?? 0) + now - mark;
      mark = now;
    }
    original(target, ctx, meshes, profile ? { ...camera, onStage } : camera);
    times.push(performance.now() - start);
    if (profile) stages.push(totals);
    if (previous !== undefined) intervals.push(start - previous);
    previous = start;
    if (!shape) {
      const shown = meshes.filter(m => m.input.checked);
      shape = {
        parts: shown.length, faces: shown.reduce((sum, m) => sum + m.faces.length, 0),
        canvas: [canvas.width, canvas.height], scale: devicePixelRatio,
      };
      first = Date.now();
    }
  };
  try {
    canvas.focus();
    for (let i = 0; i < 40; i++) {
      const before = times.length;
      key(canvas, "ArrowRight");
      await next();
      if (times.length === before) throw new Error("Orbit failed");
    }
  } finally {
    window.raster = original;
  }
  key(canvas, "r");
  window.studyStage = "reset";
  await next();
  await next();
  const ctx = canvas.getContext("2d");
  const rgba = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
  let coverage = 0;
  for (let i = 3; i < rgba.length; i += 4) if (rgba[i]) coverage++;
  const digest = await crypto.subtle.digest("SHA-256", rgba);
  window.studyStage = "focus";
  const review = action();
  review.focus();
  review.click();
  const panel = document.getElementById("panel");
  const opened = !panel.hidden && panel.contains(document.activeElement);
  key(document.activeElement, "Escape");
  const focusRestored = opened && panel.hidden && document.activeElement === review;
  window.studyStage = "summary";
  const summary = await fetch("latest/summary");
  if (!summary.ok) throw new Error("Review unavailable");
  document.removeEventListener("visibilitychange", checkVisibility);
  delete window.studyStage;
  function stats(values) {
    const sorted = values.slice(5).sort((a, b) => a - b);
    const at = p => Number(sorted[Math.floor(sorted.length * p)].toFixed(2));
    return { p50: at(0.5), p95: at(0.95) };
  }
  return {
    candidate: (await summary.json()).candidate, ...shape, coverage, focusRestored, hidden,
    pixels: Array.from(new Uint8Array(digest), value => value.toString(16).padStart(2, "0")).join(""),
    first, drawMs: stats(times), intervalMs: stats(intervals),
    stageMs: profile ? Object.fromEntries(Object.keys(stages[0]).map(key =>
      [key, stats(stages.map(row => row[key]))])) : null,
  };
}
