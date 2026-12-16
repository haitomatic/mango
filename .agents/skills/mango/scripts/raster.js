// A CPU depth buffer keeps the file usable offline without WebGL or a graphics library.
// A mesh may carry a pose: a 3x3 rotation then a translation, applied before its offset.
// Lines and dots are drawn over the shaded image: lines only where no surface is nearer.
function raster(canvas, ctx, meshes, options) {
  const { onStage } = options;
  const { zoom, yaw, tilt, panX, panY, radius, clip, selected, pick, lines = [], dots = [] } = options;
  const { width: w, height: h } = canvas;
  // A moving viewport owns its scratch buffers. Standalone previews can still draw a single frame.
  const buffers = options.buffers ?? {};
  if (buffers.frame?.width !== w || buffers.frame?.height !== h) {
    buffers.frame = ctx.createImageData(w, h);
    buffers.depth = new Float32Array(w * h);
  } else {
    buffers.frame.data.fill(0);
  }
  const { frame, depth } = buffers;
  depth.fill(Infinity);
  const scale = (0.44 * zoom * Math.min(w, h)) / radius;
  const originX = w * (0.5 + panX),
    originY = h * (0.46 + panY);
  const c = Math.cos(yaw),
    s = Math.sin(yaw),
    u = Math.cos(tilt),
    v = Math.sin(tilt);
  // Store screen X/Y, depth and the X coordinate used for section cuts.
  // Meshes are drawn sequentially, so only the largest needs scratch space.
  function project(x, y, z, out, i = 0) {
    const d = c * y - s * x;
    out[i] = originX + scale * (c * x + s * y);
    out[i + 1] = originY - scale * (v * d + u * z);
    out[i + 2] = scale * (u * d - v * z);
    out[i + 3] = x;
    return out;
  }
  // Keep the three hot loops separate. Combining them slows dense assemblies in WebKit.
  // Pass the drawing buffers directly so the triangle loop needs no captured state.
  function projectVertices(points, pose, offset, view) {
    for (let i = 0; i < points.length; i++) {
      const point = points[i], x = point[0], y = point[1], z = point[2];
      if (pose) {
        project(
          pose[0] * x + pose[1] * y + pose[2] * z + pose[9] + offset[0],
          pose[3] * x + pose[4] * y + pose[5] * z + pose[10] + offset[1],
          pose[6] * x + pose[7] * y + pose[8] * z + pose[11] + offset[2],
          view, 4 * i,
        );
      } else project(x + offset[0], y + offset[1], z + offset[2], view, 4 * i);
    }
  }
  function drawTriangles(faces, color, index, { vertices: view, frame, depth }, clip, pick) {
    const { width: w, height: h, data: pixels } = frame;
    for (const face of faces) {
      const a = 4 * face[0], b = 4 * face[1], t = 4 * face[2];
      const x = view[a], y = view[a + 1];
      const bx = view[b], by = view[b + 1], tx = view[t], ty = view[t + 1];
      const dx = bx - x, dy = by - y, ex = tx - x, ey = ty - y;
      const nz = dx * ey - dy * ex;
      if (nz === 0 || (nz > 0 && clip == null)) continue; // Back face or edge-on
      // Fine CAD details often lie between pixel centers. Skip their lighting and depth work.
      const x0 = Math.max(0, Math.ceil(Math.min(x, bx, tx))),
        x1 = Math.min(w - 1, Math.max(x, bx, tx));
      if (x0 > x1) continue;
      const y0 = Math.max(0, Math.ceil(Math.min(y, by, ty))),
        y1 = Math.min(h - 1, Math.max(y, by, ty));
      if (y0 > y1) continue;
      const z = view[a + 2], dz = view[b + 2] - z, ez = view[t + 2] - z;
      const nx = dy * ez - dz * ey, ny = dz * ex - dx * ez;
      const light = Math.max(0, (-0.45 * nx - 0.75 * ny - 0.48 * nz) / Math.hypot(nx, ny, nz));
      const diffuse = 0.53 + 0.55 * light, ambient = 10 * light;
      const r = color[0] * diffuse + ambient, g = color[1] * diffuse + ambient, bg = color[2] * diffuse + ambient;
      for (let j = y0; j <= y1; j++)
        for (let i = x0; i <= x1; i++) {
          const p = ((i - x) * ey - (j - y) * ex) / nz,
            q = ((j - y) * dx - (i - x) * dy) / nz;
          if (p < 0 || q < 0 || p + q > 1) continue;
          const k = j * w + i,
            d = z + p * dz + q * ez;
          if (d >= depth[k]) continue;
          if (clip != null && view[a + 3] * (1 - p - q) + p * view[b + 3] + q * view[t + 3] > clip)
            continue;
          if (pick) pick[k] = index + 1;
          depth[k] = d;
          pixels[4 * k] = r;
          pixels[4 * k + 1] = g;
          pixels[4 * k + 2] = bg;
          pixels[4 * k + 3] = 255;
        }
    }
  }
  function shadeContacts({ frame, depth }, clientWidth) {
    const { width: w, height: h, data: pixels } = frame;
    // Contact shading highlights the boundaries of holes and overlapping silhouettes.
    const step = Math.max(2, Math.round((w / clientWidth) * 3));
    for (let y = step; y < h - step; y++)
      for (let x = step; x < w - step; x++) {
        const k = y * w + x,
          d = depth[k];
        if (d === Infinity) continue;
        const concavity =
          2 * d - Math.min(depth[k - step] + depth[k + step], depth[k - step * w] + depth[k + step * w]);
        if (concavity > step && concavity < 10 * step)
          for (let i = 0; i < 3; i++) pixels[4 * k + i] *= 0.8;
      }
  }
  onStage?.("setup");
  for (const [index, mesh] of meshes.entries()) {
    const { input, points, faces, rgb, offset = [0, 0, 0], pose } = mesh;
    if (!input.checked) continue;
    const length = points.length * 4;
    if (!buffers.vertices || buffers.vertices.length < length) buffers.vertices = new Float64Array(length);
    projectVertices(points, pose, offset, buffers.vertices);
    onStage?.("projection");
    // Selection is shared across all faces of this part.
    const chosen = selected instanceof Set ? selected.has(mesh.id) : selected === mesh.id;
    const color = chosen ? [48, 116, 226] : rgb;
    drawTriangles(faces, color, index, buffers, clip, pick);
    onStage?.("triangles");
  }
  shadeContacts(buffers, canvas.clientWidth);
  onStage?.("shading");
  ctx.putImageData(frame, 0, 0);
  onStage?.("transfer");
  ctx.lineCap = ctx.lineJoin = "round";
  if (!lines.length && !dots.length) return;
  // Keep projection on Float64Array storage for meshes and overlays alike.
  // A segment needs only its two endpoints, regardless of the length of the trail.
  const start = buffers.start ??= new Float64Array(4);
  const end = buffers.end ??= new Float64Array(4);
  const px = w / canvas.clientWidth;
  const open = (i, j, d) =>
    i < 0 || j < 0 || i > w - 1 || j > h - 1 || d - 2 * px <= depth[Math.round(j) * w + Math.round(i)];
  for (const { points, rgb, width = 2, dash = [], offset = [0, 0, 0] } of lines) {
    ctx.strokeStyle = `rgb(${rgb})`;
    ctx.lineWidth = width * px;
    ctx.setLineDash(dash.map((n) => n * px));
    // Runs behind a part are drawn faintly, like hidden lines, and each run keeps its place in the
    // dash pattern. Points carry the distance travelled along the line as a fourth value.
    let run = [],
      seen = true,
      travelled = 0,
      last = null;
    const finish = () => {
      if (run.length > 1) {
        ctx.globalAlpha = seen ? 1 : 0.35;
        ctx.lineDashOffset = run[0][3];
        ctx.beginPath();
        run.forEach(([i, j], n) => (n ? ctx.lineTo(i, j) : ctx.moveTo(i, j)));
        ctx.stroke();
      }
      run = [];
    };
    for (const [x, y, z] of points) {
      const next = project(x + offset[0], y + offset[1], z + offset[2], last === start ? end : start);
      const from = last ?? next,
        length = Math.hypot(next[0] - from[0], next[1] - from[1]),
        steps = Math.ceil(length / 2);
      for (let n = last ? 1 : 0; n <= steps; n++) {
        const f = steps ? n / steps : 1;
        if (n) travelled += length / steps;
        const at = [0, 1, 2].map((k) => from[k] + f * (next[k] - from[k]));
        at.push(travelled);
        const visible = open(at[0], at[1], at[2]);
        if (run.length && visible !== seen) {
          const joint = run.at(-1);
          finish();
          run.push(joint);
        }
        seen = visible;
        run.push(at);
      }
      last = next;
    }
    finish();
  }
  ctx.globalAlpha = 1;
  ctx.setLineDash([]);
  // A dot marks a point that matters even inside a part, such as a pen tip, so it is never hidden.
  for (const { at, rgb, size = 5, offset = [0, 0, 0] } of dots) {
    const [i, j] = project(at[0] + offset[0], at[1] + offset[1], at[2] + offset[2], start);
    ctx.beginPath();
    ctx.arc(i, j, size * px, 0, 2 * Math.PI);
    ctx.fillStyle = `rgb(${rgb})`;
    ctx.fill();
    ctx.lineWidth = 2 * px;
    ctx.strokeStyle = "#fffefa";
    ctx.stroke();
  }
}
