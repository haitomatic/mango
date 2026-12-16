// Compare the shared CPU renderer across revisions using the same saved assembly.
// Run with Node outside the test suite. Timing varies by machine and process load.
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { compileFunction } from "node:vm";

if (process.argv.length !== 3) {
  console.error("Usage: node tools/profile_studio.mjs path/to/runs/NNN/preview.html");
  process.exit(2);
}

// Read only the embedded JSON. The only code we run is the checkout's renderer.
const html = readFileSync(process.argv[2], "utf8");
const tag = '<script type="application/json" id="model">';
const start = html.indexOf(tag), end = html.indexOf("</script>", start + tag.length);
if (start < 0 || end < 0) throw new Error("Expected a Mango preview with an embedded model.");
const model = JSON.parse(html.slice(start + tag.length, end));
if (!model.meshes?.length) throw new Error("The preview has no meshes.");
const script = new URL("../.agents/skills/mango/scripts/raster.js", import.meta.url);
const raster = compileFunction(readFileSync(script, "utf8") + "\nreturn raster;")();

const canvas = { width: 1024, height: 595, clientWidth: 1280 };
const ctx = {
  createImageData: (width, height) => ({ width, height, data: new Uint8ClampedArray(width * height * 4) }),
  putImageData(frame) { this.pixels = frame.data; },
  setLineDash() {},
};
const meshes = model.meshes.map((mesh, i) => ({
  ...mesh, input: { checked: true }, rgb: [155, 90, 35], offset: [1, 0, -2],
  pose: i % 2 ? [0.8, -0.6, 0, 0.6, 0.8, 0, 0, 0, 1, 1, 2, 3] : null,
}));
const options = {
  zoom: 1, yaw: 0.68, tilt: 0.85, panX: 0, panY: 0, radius: 108, buffers: {},
  selected: new Set([(meshes[1] ?? meshes[0]).id]),
};
const times = [], digest = createHash("sha256");
for (let i = 0; i < 30; i++) {
  options.yaw += 0.03;
  options.clip = i % 3 === 2 ? 7 : null;
  options.pick = i % 5 === 0 ? new Uint32Array(canvas.width * canvas.height) : null;
  const before = performance.now();
  raster(canvas, ctx, meshes, options);
  const elapsed = performance.now() - before;
  if (i >= 6) times.push(elapsed);
  digest.update(ctx.pixels);
  if (options.pick) digest.update(options.pick);
}
times.sort((a, b) => a - b);
const percentile = fraction => Number(times[Math.floor(times.length * fraction)].toFixed(2));
console.log(JSON.stringify({
  faces: meshes.reduce((count, mesh) => count + mesh.faces.length, 0),
  sha256: digest.digest("hex"), p50_ms: percentile(0.5), p95_ms: percentile(0.95),
}));
