// Playwright CLI run-code file. Open a Studio result to orbit or pause a saved
// motion to time the whole recording. Run the two cases separately.
async page => {
  const canvas = page.locator("article > canvas");
  const slider = page.getByRole("slider", { name: "Time" });
  const play = page.getByRole("button", { name: "Play", exact: true });
  const playback = await slider.isVisible();
  if (playback && !await play.isVisible()) throw new Error("Pause playback before profiling.");
  const results = [];
  for (let trial = 0; trial < 3; trial++) {
    if (playback) await slider.press("Home");
    else await canvas.press("r");
    const collect = await canvas.evaluateHandle(async canvas => {
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      const original = window.raster;
      const draws = [], intervals = [];
      let last, model;
      window.raster = (target, ctx, meshes, options) => {
        const start = performance.now();
        original(target, ctx, meshes, options);
        // Exclude the full-resolution idle redraw and any secondary viewports.
        if (target !== canvas || !options.buffers) return;
        draws.push(performance.now() - start);
        if (last !== undefined) intervals.push(start - last);
        last = start;
        if (!model) {
          const visible = meshes.filter(mesh => mesh.input.checked);
          model = {
            size: [canvas.width, canvas.height], parts: visible.length,
            posed: visible.filter(mesh => mesh.pose).length,
            faces: visible.reduce((count, mesh) => count + mesh.faces.length, 0),
          };
        }
      };
      return () => {
        window.raster = original;
        if (intervals.length < 20) throw new Error("Use a longer recording or a larger Studio window.");
        function stats(samples) {
          const values = samples.slice(10).sort((a, b) => a - b);
          const at = p => Number(values[Math.floor(values.length * p)].toFixed(2));
          return { p50: at(0.5), p95: at(0.95) };
        }
        return { ...model, frames: draws.length, drawMs: stats(draws), intervalMs: stats(intervals) };
      };
    });
    try {
      if (playback) {
        const duration = Number(await slider.getAttribute("max"));
        await play.click();
        await play.waitFor({ state: "visible", timeout: (duration + 10) * 1000 });
      } else {
        const box = await canvas.boundingBox();
        await page.mouse.move(box.x + box.width * 0.25, box.y + box.height * 0.45);
        await page.mouse.down();
        try {
          await page.mouse.move(box.x + box.width * 0.75, box.y + box.height * 0.65, { steps: 90 });
        } finally {
          await page.mouse.up();
        }
      }
    } finally {
      results.push(await collect.evaluate(finish => finish()));
      await collect.dispose();
    }
  }
  if (playback) await slider.press("Home");
  else await canvas.press("r");
  return results;
}
