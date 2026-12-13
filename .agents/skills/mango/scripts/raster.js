// A CPU depth buffer keeps the file usable offline without WebGL or a graphics library.
function raster(canvas, ctx, meshes, { zoom, yaw, tilt, panX, panY, radius, clip, selected, pick }) {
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
  for (const [index, mesh] of meshes.entries()) {
    const { input, points, faces, rgb, offset = [0, 0, 0] } = mesh;
    if (!input.checked) continue;
    const view = points.map(([x, y, z]) => {
      x += offset[0];
      y += offset[1];
      z += offset[2];
      const d = c * y - s * x;
      return [
        originX + scale * (c * x + s * y),
        originY - scale * (v * d + u * z),
        scale * (u * d - v * z),
        x,
      ];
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
}
