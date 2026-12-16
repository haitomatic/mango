/** @typedef {{id:string,name:string,color:string,points:number[][],faces:number[][]}} Mesh */
/** @typedef {Mesh & {input:{checked:boolean},low:number[],high:number[],center:number[],rgb:number[]}} Part */
/** @typedef {{yaw:number,tilt:number,zoom:number,panX:number,panY:number,spread:number,cut:number|null}} View */
/** @typedef {{points:number[][],rgb:number[],width?:number,dash?:number[]}} Line */
/** @typedef {{at:number[],rgb:number[],size?:number}} Dot */
/** @typedef {{center:number[],radius:number}} Scene */

/**
 * Draw an assembly on a 2D canvas and turn pointer and key input into camera moves.
 * @param {HTMLCanvasElement} canvas
 * @param {{select?:(id:string|null)=>void, escape:()=>boolean, fitAll?:boolean}} hooks
 */
export function viewport(canvas, hooks) {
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
    spread = 0,
    cut = null,
    width = 0;
  // While a scene is staged the camera holds still around it and parts move by pose.
  /** @type {Scene|null} */
  let stage = null;
  // Reuse scratch storage while the camera or model is moving. Release it on the idle redraw.
  let buffers;
  /** @type {{lines:Line[],dots:Dot[],moving:boolean}} */
  let overlay = { lines: [], dots: [], moving: false };
  function draw() {
    pending = false;
    if (!canvas.clientWidth || !canvas.clientHeight) return;
    const w = canvas.clientWidth,
      h = canvas.clientHeight;
    const moving = drag || overlay.moving;
    const ratio = Math.min(moving ? 0.8 : 1.6, Math.sqrt(1600000 / (w * h)));
    const widthPx = Math.round(w * ratio), heightPx = Math.round(h * ratio);
    if (canvas.width !== widthPx) canvas.width = widthPx;
    if (canvas.height !== heightPx) canvas.height = heightPx;
    buffers = moving ? buffers ?? {} : undefined;
    // Staged playback ignores clicks. Clear old IDs before reusing a normal frame.
    if (stage || !hooks.select) camera.pick = null;
    else if (camera.pick?.length === widthPx * heightPx) camera.pick.fill(0);
    else camera.pick = new Uint32Array(widthPx * heightPx);
    camera.clip = cut == null || stage ? null : (width * cut) / 100;
    const offset = stage ? stage.center.map((v) => -v) : [0, 0, 0];
    const lines = overlay.lines.map((line) => ({ ...line, offset }));
    const dots = overlay.dots.map((dot) => ({ ...dot, offset }));
    window.raster(canvas, ctx, meshes, { ...camera, lines, dots, buffers });
  }
  function redraw() {
    if (!pending) requestAnimationFrame(draw);
    pending = true;
  }
  function fit() {
    if (stage) {
      for (const m of meshes) m.offset = stage.center.map((v) => -v);
      Object.assign(camera, { radius: stage.radius, zoom: 0.94, panX: 0, panY: 0 });
      return redraw();
    }
    const active = meshes.filter((m) => hooks.fitAll || m.input.checked);
    let low = [Infinity, Infinity, Infinity],
      high = low.map((v) => -v);
    for (const m of meshes) {
      m.delta = m.center.map((v) => v * spread * 0.75);
      if (!hooks.fitAll && !m.input.checked) continue;
      for (let k = 0; k < 3; k++) {
        low[k] = Math.min(low[k], m.low[k] + m.delta[k]);
        high[k] = Math.max(high[k], m.high[k] + m.delta[k]);
      }
    }
    const center = low.map((v, k) => (active.length ? (v + high[k]) / 2 : 0));
    let radius = 1;
    for (const m of meshes) {
      m.offset = m.delta.map((v, k) => v - center[k]);
      if (!hooks.fitAll && !m.input.checked) continue;
      for (const [x, y, z] of m.points)
        radius = Math.max(radius, Math.hypot(x + m.offset[0], y + m.offset[1], z + m.offset[2]));
    }
    Object.assign(camera, { radius, zoom: 0.94, panX: 0, panY: 0.025 });
    redraw();
  }
  function reset() {
    spread = 0;
    cut = null;
    Object.assign(camera, { yaw: 0.68, tilt: 0.58 });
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
  function pan(x, y) {
    camera.panX += x;
    camera.panY += y;
    redraw();
  }
  const pointers = new Map();
  function distance() {
    const [a, b] = pointers.values();
    return Math.hypot(a.x - b.x, a.y - b.y);
  }
  canvas.onpointerdown = (e) => {
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    canvas.setPointerCapture(e.pointerId);
    drag = { x: e.clientX, y: e.clientY, moved: pointers.size > 1 ? Infinity : 0 };
  };
  canvas.onpointermove = (e) => {
    if (!drag || !pointers.has(e.pointerId)) return;
    const before = pointers.size === 2 ? distance() : 0;
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pointers.size > 1) {
      drag.moved = Infinity;
      if (before) zoom(distance() / before);
      return;
    }
    const dx = e.clientX - drag.x,
      dy = e.clientY - drag.y;
    drag = { x: e.clientX, y: e.clientY, moved: drag.moved + Math.hypot(dx, dy) };
    if (e.shiftKey) pan(dx / canvas.clientWidth, dy / canvas.clientHeight);
    else orbit(-dx * 0.009, dy * 0.009);
  };
  canvas.onpointerup = (e) => {
    if (drag?.moved < 4 && hooks.select && camera.pick && !stage) {
      const x = Math.floor((e.offsetX * canvas.width) / canvas.clientWidth);
      const y = Math.floor((e.offsetY * canvas.height) / canvas.clientHeight);
      hooks.select(meshes[camera.pick[y * canvas.width + x] - 1]?.id ?? null);
    }
  };
  canvas.onlostpointercapture = (e) => {
    pointers.delete(e.pointerId);
    const remaining = pointers.values().next().value;
    drag = remaining ? { ...remaining, moved: Infinity } : null;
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
      const [x, y] = moves[e.key];
      if (e.shiftKey) pan(x / 4, -y / 4);
      else orbit(x, y);
    }
    if (e.key === "+" || e.key === "=") zoom(1.2);
    if (e.key === "-") zoom(1 / 1.2);
    if (e.key === "f" || e.key === "F") fit();
    if (e.key === "r" || e.key === "R") reset();
    if (e.key === "Escape" && hooks.escape()) e.stopPropagation();
  };
  new ResizeObserver(redraw).observe(canvas);
  return {
    fit,
    redraw,
    reset,
    zoom,
    orbit,
    top() {
      camera.yaw = 0;
      camera.tilt = Math.PI / 2;
      fit();
    },
    /** @param {number} amount from 0 (assembled) to 1 */
    explode(amount) {
      spread = amount;
      fit();
    },
    /** @param {number|null} position percent of the width from the centre, or null for no cut */
    section(position) {
      cut = position;
      redraw();
    },
    get spread() {
      return spread;
    },
    get cut() {
      return cut;
    },
    /** @returns {View} */
    save() {
      const { yaw, tilt, zoom, panX, panY } = camera;
      return { yaw, tilt, zoom, panX, panY, spread, cut };
    },
    /** @param {View} state */
    restore(state) {
      spread = state.spread;
      cut = state.cut;
      fit();
      Object.assign(camera, {
        yaw: state.yaw,
        tilt: state.tilt,
        zoom: state.zoom,
        panX: state.panX,
        panY: state.panY,
      });
      redraw();
    },
    /**
     * Hold the camera on a fixed scene, assembled and uncut, or return to fitting the parts.
     * @param {Scene|null} scene in the preview frame
     */
    stage(scene) {
      stage = scene;
      if (!scene) {
        for (const m of meshes) delete m.pose;
        overlay = { lines: [], dots: [], moving: false };
      }
      fit();
    },
    /**
     * Place parts and paths for one moment of the staged scene. Lower resolution while moving.
     * @param {Map<string, number[]>} poses rotation then translation, by part ID
     * @param {{lines:Line[],dots:Dot[],moving:boolean}} marks
     */
    pose(poses, marks) {
      for (const m of meshes) m.pose = poses.get(m.id);
      overlay = marks;
      redraw();
    },
    /** @param {string[]} ids parts to highlight, empty for none */
    highlight(ids) {
      camera.selected = ids.length ? new Set(ids) : null;
      redraw();
    },
    /** @param {{size:number[],meshes:Mesh[]}} model @returns {Part[]} */
    load(model) {
      width = model.size[0];
      camera.pick = null;
      buffers = undefined;
      stage = null;
      overlay = { lines: [], dots: [], moving: false };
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
