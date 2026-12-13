/** @typedef {{id:string,name:string,color:string,points:number[][],faces:number[][]}} Mesh */

/** @param {HTMLCanvasElement} canvas @param {(id:string|null)=>void} select */
export function viewport(canvas, select) {
  const ctx = canvas.getContext("2d");
  const camera = {
    yaw: 0,
    tilt: 0,
    radius: 1,
    zoom: 1,
    panX: 0,
    panY: 0,
    clip: null,
    selected: null,
    pick: null,
  };
  let meshes = [],
    drag = null,
    pending = false,
    exploded = false,
    width = 0;
  function draw() {
    pending = false;
    if (!canvas.clientWidth || !canvas.clientHeight) return;
    const w = canvas.clientWidth,
      h = canvas.clientHeight;
    const ratio = Math.min(drag ? 0.8 : 1.6, Math.sqrt(1600000 / (w * h)));
    canvas.width = Math.round(w * ratio);
    canvas.height = Math.round(h * ratio);
    camera.pick = new Uint32Array(canvas.width * canvas.height);
    window.raster(canvas, ctx, meshes, camera);
  }
  function redraw() {
    if (!pending) requestAnimationFrame(draw);
    pending = true;
  }
  function fit() {
    const active = meshes.filter((m) => m.input.checked);
    let low = [Infinity, Infinity, Infinity],
      high = low.map((v) => -v);
    for (const m of meshes) {
      m.delta = m.center.map((v) => (exploded ? v * 0.75 : 0));
      if (!m.input.checked) continue;
      for (let k = 0; k < 3; k++) {
        low[k] = Math.min(low[k], m.low[k] + m.delta[k]);
        high[k] = Math.max(high[k], m.high[k] + m.delta[k]);
      }
    }
    const center = low.map((v, k) => (active.length ? (v + high[k]) / 2 : 0));
    let radius = 1;
    for (const m of meshes) {
      m.offset = m.delta.map((v, k) => v - center[k]);
      if (!m.input.checked) continue;
      for (const [x, y, z] of m.points)
        radius = Math.max(radius, Math.hypot(x + m.offset[0], y + m.offset[1], z + m.offset[2]));
    }
    Object.assign(camera, { radius, zoom: 0.94, panX: 0, panY: 0.025 });
    redraw();
  }
  function reset() {
    exploded = false;
    Object.assign(camera, { yaw: 0.68, tilt: 0.58, clip: null });
    for (const id of ["cut", "explode"])
      document.getElementById(id).setAttribute("aria-pressed", "false");
    slider.hidden = true;
    slider.value = "0";
    fit();
  }
  function orbit(x, y) {
    camera.yaw += x;
    camera.tilt = Math.min(Math.PI / 2, Math.max(-Math.PI / 2, camera.tilt + y));
    redraw();
  }
  function zoom(factor) {
    camera.zoom = Math.max(0.15, Math.min(10, camera.zoom * factor));
    redraw();
  }
  const slider = /** @type {HTMLInputElement} */ (document.getElementById("slice"));
  slider.oninput = () => {
    camera.clip = (width * Number(slider.value)) / 100;
    redraw();
  };
  document.getElementById("cut").onclick = (e) => {
    slider.hidden = !slider.hidden;
    /** @type {HTMLElement} */ (e.currentTarget).setAttribute("aria-pressed", String(!slider.hidden));
    camera.clip = slider.hidden ? null : (width * Number(slider.value)) / 100;
    redraw();
  };
  document.getElementById("explode").onclick = (e) => {
    exploded = !exploded;
    /** @type {HTMLElement} */ (e.currentTarget).setAttribute("aria-pressed", String(exploded));
    fit();
  };
  document.getElementById("fit").onclick = fit;
  document.getElementById("reset").onclick = reset;
  document.getElementById("top").onclick = () => {
    camera.yaw = 0;
    camera.tilt = Math.PI / 2;
    fit();
  };
  document.getElementById("plus").onclick = () => zoom(1.2);
  document.getElementById("minus").onclick = () => zoom(1 / 1.2);
  canvas.onpointerdown = (e) => {
    canvas.setPointerCapture(e.pointerId);
    drag = { x: e.clientX, y: e.clientY, moved: 0 };
  };
  canvas.onpointermove = (e) => {
    if (!drag) return;
    const dx = e.clientX - drag.x,
      dy = e.clientY - drag.y;
    drag = { x: e.clientX, y: e.clientY, moved: drag.moved + Math.hypot(dx, dy) };
    if (e.shiftKey) {
      camera.panX += dx / canvas.clientWidth;
      camera.panY += dy / canvas.clientHeight;
      redraw();
    } else orbit(-dx * 0.009, dy * 0.009);
  };
  canvas.onpointerup = (e) => {
    if (drag?.moved < 4 && camera.pick) {
      const x = Math.floor((e.offsetX * canvas.width) / canvas.clientWidth);
      const y = Math.floor((e.offsetY * canvas.height) / canvas.clientHeight);
      select(meshes[camera.pick[y * canvas.width + x] - 1]?.id ?? null);
    }
  };
  canvas.onlostpointercapture = () => {
    drag = null;
    redraw();
  };
  canvas.onwheel = (e) => {
    e.preventDefault();
    zoom(Math.exp(-e.deltaY * 0.002));
  };
  canvas.onkeydown = (e) => {
    const moves = {
      ArrowLeft: [-0.1, 0],
      ArrowRight: [0.1, 0],
      ArrowUp: [0, 0.1],
      ArrowDown: [0, -0.1],
    };
    if (moves[e.key]) {
      e.preventDefault();
      orbit(...moves[e.key]);
    }
    if (e.key === "+" || e.key === "=") zoom(1.2);
    if (e.key === "-") zoom(1 / 1.2);
    if (e.key === "Escape") select(null);
    if (e.key === "f") fit();
  };
  new ResizeObserver(redraw).observe(canvas);
  return {
    fit,
    redraw,
    highlight(id) {
      camera.selected = id;
      redraw();
    },
    /** @param {{size:number[],meshes:Mesh[]}} model */
    load(model) {
      width = model.size[0];
      camera.selected = null;
      meshes = model.meshes.map((m) => {
        const low = [Infinity, Infinity, Infinity],
          high = low.map((v) => -v);
        for (const p of m.points)
          for (let k = 0; k < 3; k++) {
            low[k] = Math.min(low[k], p[k]);
            high[k] = Math.max(high[k], p[k]);
          }
        return {
          ...m,
          low,
          high,
          center: low.map((v, k) => (v + high[k]) / 2),
          input: { checked: true },
          rgb: m.color
            .slice(1)
            .match(/../g)
            .map((c) => parseInt(c, 16)),
        };
      });
      reset();
      return meshes;
    },
  };
}
