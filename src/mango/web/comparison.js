import { compareSizes } from "./dimensions.js";
import { viewport } from "./viewport.js";

export function alignComparison(models, id) {
  const meshes = models.map(model => model.meshes.find(mesh => mesh.id === id));
  if (!meshes.every(Boolean)) return null;
  // Preview coordinates are relative to the assembly. Align the two part centers
  // and fit their union once so toggling never rescales a changed dimension away.
  const exact = models.every(model => Object.hasOwn(model.part_bounds_mm ?? {}, id));
  const bounds = meshes.map((mesh, index) => {
    if (exact) return models[index].part_bounds_mm[id];
    const low = [Infinity, Infinity, Infinity], high = low.map(() => -Infinity);
    for (const point of mesh.points) {
      for (let k = 0; k < 3; k++) {
        low[k] = Math.min(low[k], point[k]);
        high[k] = Math.max(high[k], point[k]);
      }
    }
    return [low, high];
  });
  const aligned = meshes.map((mesh, index) => {
    const [low, high] = bounds[index];
    const center = low.map((v, k) => (v + high[k]) / 2);
    return { ...mesh, points: mesh.points.map(point => point.map((x, i) => x - center[i])) };
  });
  return { aligned, bounds, exact };
}

export function createComparison(read) {
  // Compare a single stable part ID using two verified meshes and one shared camera.
  let comparison;
  /** @param {string} id @param {string} number @param {string} [earlier] a failed run a correction answered */
  return async function comparePart(id, number, earlier) {
    if (!comparison) {
      const dialog = document.createElement("dialog");
      dialog.id = "comparison";
      dialog.setAttribute("aria-labelledby", "compare-title");
      dialog.innerHTML = `
        <div class="bar"><h2 id="compare-title"></h2><button aria-label="Close comparison">×</button></div>
        <canvas tabindex="0" aria-label="Part comparison. Drag to turn, scroll to zoom."></canvas>
        <output></output>
        <div class="versions">
          <button>Before</button><button>After</button>
        </div>`;
      document.body.append(dialog);
      dialog.querySelector("button").onclick = () => dialog.close();
      const camera = viewport(dialog.querySelector("canvas"), { escape: () => false, fitAll: true });
      comparison = { dialog, camera, generation: 0 };
      dialog.onclose = () => {
        if (dialog.open) return; // A new comparison opened before the queued close event.
        comparison.generation++;
        // Drop both meshes and their click handlers while the comparison is closed.
        for (const button of dialog.querySelectorAll(".versions button")) button.onclick = null;
        camera.load({ size: [1, 1, 1], meshes: [] });
      };
    }
    const { dialog, camera } = comparison;
    const version = ++comparison.generation;
    const title = dialog.querySelector("h2");
    const controls = dialog.querySelector(".versions");
    const output = dialog.querySelector("output");
    const scene = dialog.querySelector("canvas");
    controls.hidden = scene.hidden = true;
    title.textContent = "Comparing…";
    output.textContent = "";
    dialog.showModal();
    try {
      const history = await read("runs");
      if (!dialog.open || comparison.generation !== version) return;
      const index = history.findIndex(row => row.id === number);
      if (index < 0 || !(earlier || history[index + 1])) throw new Error();
      const previous = earlier || history[index + 1].id;
      const models = await Promise.all([previous, number].map(key => read(key + "/model")));
      if (!dialog.open || comparison.generation !== version) return;
      const result = alignComparison(models, id);
      if (!result) {
        title.textContent = "Part missing from one version";
        return;
      }
      const { aligned, exact, bounds } = result;
      title.textContent = aligned[1].name;
      scene.hidden = controls.hidden = false;
      const pair = camera.load({ size: models[1].size, meshes: aligned });
      output.textContent = (exact ? "" : "Mesh estimate · ") + compareSizes(bounds);
      const buttons = controls.querySelectorAll("button");
      function show(index) {
        pair.forEach((part, i) => {
          part.input.checked = index === i;
          buttons[i].setAttribute("aria-pressed", String(index === i));
        });
        camera.redraw();
      }
      buttons.forEach((button, i) => {
        button.textContent = i ? "After" : "Before";
        button.title = "Run " + (i ? number : previous + (earlier ? " (failed)" : ""));
        button.onclick = () => show(i);
      });
      show(1);
    } catch {
      if (comparison.generation === version) title.textContent = "Comparison unavailable";
    }
  };
}
