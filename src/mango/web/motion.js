/** @typedef {{measure:string,corner?:number,joint?:string,obstacle?:string,parts:string[],observed:number,limit:number,
 * unit:string,sample:Record<string,number>}} Failure */
/** @typedef {{at_s:number,label:string,kind:string,check?:string,first?:boolean,diagnosis?:string,parts?:string[],failure?:Failure|null}} Moment */
/** @typedef {{available:boolean,reason?:string,duration_s:number,timestep_s:number,samples:number,
 * channels:string[],trace:Record<string,number[]>,tool:{part:string,at:number[]}|null,
 * target:{requirement:string,tolerance_mm:number,path:number[][]}|null,
 * chains:Record<string,{joint:string,axis:number[],origin:number[]}[]>,
 * placement:{status:string,worst_mm:number|null},marks:Moment[],obstacles?:Obstacle[],motor?:Partial<Motion>,tests?:Partial<Motion>[]}} Motion */
/** @typedef {{id:string,requirement:string,clearance_mm:number,box?:{min:number[],max:number[]},
 * cylinder?:{at:number[],radius:number,height:number}}} Obstacle */

export const same = (a, b) => Math.abs(a - b) < 1e-9;

// Rigid transforms as a 3x3 rotation then a translation, the same rule simulate.py replays.
function turn(axis, angle, origin) {
  const [x, y, z] = axis,
    c = Math.cos(angle),
    s = Math.sin(angle),
    k = 1 - c;
  const r = [
    c + x * x * k, x * y * k - z * s, x * z * k + y * s,
    y * x * k + z * s, c + y * y * k, y * z * k - x * s,
    z * x * k - y * s, z * y * k + x * s, c + z * z * k,
  ];
  return [...r, ...origin.map((o, i) => o - r[3 * i] * origin[0] - r[3 * i + 1] * origin[1] - r[3 * i + 2] * origin[2])];
}
const shift = (v) => [1, 0, 0, 0, 1, 0, 0, 0, 1, ...v];
function compose(a, b) {
  const m = [];
  for (let i = 0; i < 3; i++)
    for (let j = 0; j < 3; j++) m[3 * i + j] = a[3 * i] * b[j] + a[3 * i + 1] * b[3 + j] + a[3 * i + 2] * b[6 + j];
  for (let i = 0; i < 3; i++)
    m[9 + i] = a[3 * i] * b[9] + a[3 * i + 1] * b[10] + a[3 * i + 2] * b[11] + a[9 + i];
  return m;
}
const apply = (m, p) => [0, 1, 2].map((i) => m[3 * i] * p[0] + m[3 * i + 1] * p[1] + m[3 * i + 2] * p[2] + m[9 + i]);

// The last sample at or before a time, and the channels interpolated between it and the next.
export function locate(times, t) {
  let low = 0,
    high = times.length - 1;
  if (t >= times[high]) return high;
  while (high - low > 1) {
    const mid = (low + high) >> 1;
    if (times[mid] <= t) low = mid;
    else high = mid;
  }
  return low;
}
export function sample(record, t) {
  const trace = record.trace,
    times = trace.time_s;
  const index = locate(times, t),
    next = Math.min(index + 1, times.length - 1);
  // At a failing instant the simulator recorded the exact pose, which can fall between samples.
  const exact = record.marks.find((m) => m.failure && same(m.at_s, t))?.failure?.sample;
  if (exact) return { index, value: (name) => exact[name] };
  const f = next > index ? Math.min(1, Math.max(0, (t - times[index]) / (times[next] - times[index]))) : 0;
  return { index, value: (name) => trace[name][index] + f * (trace[name][next] - trace[name][index]) };
}
// Each part in the preview frame: into the plan's frame, along its joints and the body, and back.
export function poses(playback, parts, value) {
  const { record, origin } = playback,
    trace = record.trace;
  const x0 = trace.x_mm[0],
    y0 = trace.y_mm[0];
  const yaw = ((value("heading_deg") - trace.heading_deg[0]) * Math.PI) / 180;
  const body = compose(shift([value("x_mm") - x0, value("y_mm") - y0, 0]), turn([0, 0, 1], yaw, [x0, y0, 0]));
  const into = shift(origin),
    out = shift(origin.map((v) => -v));
  const rigid = compose(out, compose(body, into));
  const found = new Map();
  for (const m of parts) {
    if (!record.chains[m.id]?.length) {
      found.set(m.id, rigid);
      continue;
    }
    let pose = body;
    for (const link of record.chains[m.id])
      pose = compose(pose, turn(link.axis, (value(link.joint + "_deg") * Math.PI) / 180, link.origin));
    found.set(m.id, compose(out, compose(pose, into)));
  }
  return found;
}
// The point the path follows: the tool tip when there is one, otherwise the drive centre.
export function tracked(playback, value) {
  const { record, origin } = playback;
  const [x, y] = record.tool ? [value("tool_x_mm"), value("tool_y_mm")] : [value("x_mm"), value("y_mm")];
  return [x - origin[0], y - origin[1], (record.tool?.at[2] ?? 0) - origin[2]];
}
export const at = (record, index) => (name) => record.trace[name][index];

// An obstacle's edges in the preview frame: a box's twelve, or a cylinder's two rims and four sides.
/** @param {Obstacle} o @param {number[]} origin @returns {number[][][]} */
export function outline(o, origin) {
  const at = (x, y, z) => [x - origin[0], y - origin[1], z - origin[2]];
  if (o.box) {
    const [a, b] = [o.box.min, o.box.max];
    const ring = (z) => [at(a[0], a[1], z), at(b[0], a[1], z), at(b[0], b[1], z), at(a[0], b[1], z), at(a[0], a[1], z)];
    const corners = [[a[0], a[1]], [b[0], a[1]], [b[0], b[1]], [a[0], b[1]]];
    const sides = corners.map(([x, y]) => [at(x, y, a[2]), at(x, y, b[2])]);
    return [ring(a[2]), ring(b[2]), ...sides];
  }
  const { at: [cx, cy], radius, height } = o.cylinder;
  const round = (z) => Array.from({ length: 49 }, (_, i) =>
    at(cx + radius * Math.cos((i * Math.PI) / 24), cy + radius * Math.sin((i * Math.PI) / 24), z));
  const sides = [0, 1, 2, 3].map((k) => [0, height].map((z) =>
    at(cx + radius * Math.cos((k * Math.PI) / 2), cy + radius * Math.sin((k * Math.PI) / 2), z)));
  return [round(0), round(height), ...sides];
}

// Fix the camera once around everything the run reaches, so playback never rescales the view.
export function scene(playback, parts) {
  const { record, showParts, requested, walls } = playback;
  const samples = record.trace.time_s.length;
  const stride = Math.max(1, Math.floor(samples / 1500));
  const sizes = showParts ? parts.map(m => Math.hypot(...m.high.map((v, k) => v - m.low[k])) / 2) : [];
  // Keep the original tight framing without spreading a whole run onto the JS call stack.
  const frames = Math.ceil((samples - 1) / stride) + 1;
  const points = new Float64Array(frames * (1 + sizes.length) * 4);
  const low = [Infinity, Infinity, Infinity], high = [-Infinity, -Infinity, -Infinity];
  let end = 0;
  function include(point, radius) {
    for (let k = 0; k < 3; k++) {
      low[k] = Math.min(low[k], point[k] - radius);
      high[k] = Math.max(high[k], point[k] + radius);
    }
  }
  function remember(point, radius) {
    include(point, radius);
    points.set(point, end);
    points[end + 3] = radius;
    end += 4;
  }
  for (let n = 0; n < frames; n++) {
    const value = at(record, Math.min(n * stride, samples - 1));
    remember(tracked(playback, value), 0);
    if (!showParts) continue;
    const placed = poses(playback, parts, value);
    parts.forEach((m, i) => remember(apply(placed.get(m.id), m.center), sizes[i]));
  }
  function paths(visit) {
    for (const point of requested) visit(point, 0);
    for (const wall of walls) for (const edge of wall.edges) for (const point of edge) visit(point, 0);
  }
  paths(include);
  const [x, y, z] = low.map((v, k) => (v + high[k]) / 2);
  let radius = 1;
  for (let i = 0; i < end; i += 4) {
    radius = Math.max(radius, Math.hypot(points[i] - x, points[i + 1] - y, points[i + 2] - z) + points[i + 3]);
  }
  paths(([a, b, c]) => { radius = Math.max(radius, Math.hypot(a - x, b - y, c - z)); });
  return { center: [x, y, z], radius: showParts ? radius : 1.3 * radius };
}
