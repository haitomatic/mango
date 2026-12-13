// A CPU depth buffer keeps the file usable offline without WebGL or a graphics library.
// A mesh may carry a pose: a 3x3 rotation then a translation, applied before its offset.
// Lines and dots are drawn over the shaded image: lines only where no surface is nearer.
function raster(canvas, ctx, meshes, options) {
  const { zoom, yaw, tilt, panX, panY, radius, clip, selected, pick, lines = [], dots = [] } = options;
  const { width: w, height: h } = canvas;
  const frame = ctx.createImageData(w, h),
    pixels = frame.data;
  const depth = new Float32Array(w * h).fill(Infinity);
  const scale = (0.44 * zoom * Math.min(w, h)) / radius;
  const originX = w * (0.5 + panX),
    originY = h * (0.46 + panY);
  const c = Math.cos(yaw),
    s = Math.sin(yaw),
    u = Math.cos(tilt),
    v = Math.sin(tilt);
  const project = (x, y, z) => {
    const d = c * y - s * x;
    return [originX + scale * (c * x + s * y), originY - scale * (v * d + u * z), scale * (u * d - v * z), x];
  };
  for (const [index, mesh] of meshes.entries()) {
    const { input, points, faces, rgb, offset = [0, 0, 0], pose } = mesh;
    if (!input.checked) continue;
    const view = points.map(([x, y, z]) => {
      if (pose)
        [x, y, z] = [
          pose[0] * x + pose[1] * y + pose[2] * z + pose[9],
          pose[3] * x + pose[4] * y + pose[5] * z + pose[10],
          pose[6] * x + pose[7] * y + pose[8] * z + pose[11],
        ];
      return project(x + offset[0], y + offset[1], z + offset[2]);
    });
    for (const [a, b, t] of faces) {
      const [x, y, z] = view[a],
        [bx, by, bz] = view[b],
        [tx, ty, tz] = view[t];
      const dx = bx - x,
        dy = by - y,
        dz = bz - z,
        ex = tx - x,
        ey = ty - y,
        ez = tz - z;
      const nx = dy * ez - dz * ey,
        ny = dz * ex - dx * ez,
        nz = dx * ey - dy * ex;
      if (nz === 0 || (nz > 0 && clip == null)) continue; // Back face or edge-on
      const light = Math.max(0, (-0.45 * nx - 0.75 * ny - 0.48 * nz) / Math.hypot(nx, ny, nz));
      // Selection is blue so it never reads as a warning. Studio may pass a set of part IDs.
      const chosen = selected instanceof Set ? selected.has(mesh.id) : selected === mesh.id;
      const color = chosen ? [48, 116, 226] : rgb;
      const [r, g, bg] = color.map((ch) => ch * (0.53 + 0.55 * light) + 10 * light);
      const x0 = Math.max(0, Math.ceil(Math.min(x, bx, tx))),
        x1 = Math.min(w - 1, Math.max(x, bx, tx));
      const y0 = Math.max(0, Math.ceil(Math.min(y, by, ty))),
        y1 = Math.min(h - 1, Math.max(y, by, ty));
      for (let j = y0; j <= y1; j++)
        for (let i = x0; i <= x1; i++) {
          const p = ((i - x) * ey - (j - y) * ex) / nz,
            q = ((j - y) * dx - (i - x) * dy) / nz;
          if (p < 0 || q < 0 || p + q > 1) continue;
          const k = j * w + i,
            d = z + p * dz + q * ez;
          if (d >= depth[k]) continue;
          if (clip != null && view[a][3] * (1 - p - q) + p * view[b][3] + q * view[t][3] > clip)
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
  // Contact shading highlights the boundaries of holes and overlapping silhouettes.
  const step = Math.max(2, Math.round((w / canvas.clientWidth) * 3));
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
  ctx.putImageData(frame, 0, 0);
  const px = w / canvas.clientWidth;
  const open = (i, j, d) =>
    i < 0 || j < 0 || i > w - 1 || j > h - 1 || d - 2 * px <= depth[Math.round(j) * w + Math.round(i)];
  ctx.lineCap = ctx.lineJoin = "round";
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
      const next = project(x + offset[0], y + offset[1], z + offset[2]);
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
    const [i, j] = project(at[0] + offset[0], at[1] + offset[1], at[2] + offset[2]);
    ctx.beginPath();
    ctx.arc(i, j, size * px, 0, 2 * Math.PI);
    ctx.fillStyle = `rgb(${rgb})`;
    ctx.fill();
    ctx.lineWidth = 2 * px;
    ctx.strokeStyle = "#fffefa";
    ctx.stroke();
  }
}
