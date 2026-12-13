import { viewport } from "./viewport.js";

/** @typedef {{id:string, mass_g:number|null, source:string}} PartMass */
/** @typedef {{parts:PartMass[], status:string, missing:string[], centre_mm:number[], centre_bounds_mm:number[][],
 * support_mm:number[][], margin_mm:number, margin_lower_mm:number, inertia_kg_m2:number, total_g:number, sourced_g:number}} Balance */
/** @typedef {{name:string,instances:string[],part_number:string|null,quote:{unit_cents:number}|null,extended_cents:number|null}} Cost */
/** @typedef {{candidate:string,intent:string,downloads:string[],checks:{id:string,status:string,detail:string}[],
 * balance?:Balance,costs?:{lines:Cost[],known_subtotal_cents:number|null,basis:string},
 * energy?:{duration_s:number,peak_rpm:number,energy_wh:number[]|null}}} Summary */
/** @type {Summary|null} */
let info=null;
const buttons = selector => /** @type {NodeListOf<HTMLButtonElement>} */ (document.querySelectorAll(selector));
const get = (id) => document.getElementById(id);
const view = viewport(document.querySelector("canvas"), select);
let parts = [],
  selected = null,
  tab = "assembly",
  request = 0;
function node(tag, text, parent, css = "") {
  const element = document.createElement(tag);
  element.textContent = text;
  element.className = css;
  parent.append(element);
  return element;
}
function section(title) {
  const block = node("section", "", get("panel"));
  node("h2", title, block);
  return block;
}
function pair(block, title, value) {
  const line = node("div", "", block, "pair");
  node("span", title, line);
  node("b", value, line);
}
function support(block, balance) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 250 154");
  svg.setAttribute("role", "img");
  svg.setAttribute(
    "aria-label",
    "Top view of the wheel and glide supports with estimated centre of mass",
  );
  const [min, max] = balance.centre_bounds_mm;
  const points = [...balance.support_mm, min, max];
  const xs = points.map((p) => p[0]),
    ys = points.map((p) => p[1]);
  const scale = Math.min(
    202 / (Math.max(...xs) - Math.min(...xs)),
    106 / (Math.max(...ys) - Math.min(...ys)),
  );
  const x = (v) => 125 + scale * (v - (Math.max(...xs) + Math.min(...xs)) / 2);
  const y = (v) => 77 - scale * (v - (Math.max(...ys) + Math.min(...ys)) / 2);
  function shape(name, attrs) {
    const el = document.createElementNS(svg.namespaceURI, name);
    for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
    svg.append(el);
  }
  shape("polygon", {
    points: balance.support_mm.map((p) => [x(p[0]), y(p[1])].join(",")).join(" "),
    fill: "#d7e6e0",
    stroke: "#397361",
    "stroke-width": 1.5,
  });
  for (const p of balance.support_mm)
    shape("circle", { cx: x(p[0]), cy: y(p[1]), r: 4, fill: "#397361" });
  shape("rect", {
    x: x(min[0]),
    y: y(max[1]),
    width: (max[0] - min[0]) * scale,
    height: (max[1] - min[1]) * scale,
    fill: "none",
    stroke: "#b97700",
    "stroke-dasharray": "4 3",
  });
  shape("circle", {
    cx: x(balance.centre_mm[0]),
    cy: y(balance.centre_mm[1]),
    r: 6,
    fill: "#ffac21",
    stroke: "#714500",
    "stroke-width": 1.3,
  });
  block.append(svg);
}
function inspect() {
  const part = parts.find((m) => m.id === selected);
  const b = info.balance;
  if (part) {
    const block = section(part.name);
    const line = info.costs?.lines.find((row) => row.instances.includes(part.id));
    const body = b?.parts.find((row) => row.id === part.id);
    pair(block, "Part ID", part.id);
    pair(block, "Size", part.high.map((v, k) => +(v - part.low[k]).toFixed(2)).join(" × ") + " mm");
    if (body)
      pair(
        block,
        body.source === "estimated" ? "Assumed mass" : "Mass",
        body.mass_g ? body.mass_g + " g" : "Unknown",
      );
    if (line?.part_number) pair(block, "Part number", line.part_number);
    if (line?.quote) pair(block, "Unit price", usd(line.quote.unit_cents));
    node("button", "Isolate part", block).onclick = () => {
      for (const m of parts) m.input.checked = m === part;
      visibility();
      view.fit();
      pane("model");
    };
    node("button", "Back to assembly", block).onclick = () => select(null);
  }
  if (b?.status === "estimate") {
    const block = section("Static balance");
    support(block, b);
    node(
      "p",
      "The dot marks the estimated centre of mass. The dashed bounds show where it could shift.",
      block,
    );
    pair(block, "Support margin", b.margin_mm.toFixed(2) + " mm");
    pair(block, "Lower bound", b.margin_lower_mm.toFixed(2) + " mm");
    if (b.margin_lower_mm <= 0)
      node("p", "Stability unresolved. Mass uncertainty extends beyond the supports.", block, "warn");
    const mass = section("Mass distribution");
    pair(mass, "Estimated total", b.total_g + " g");
    pair(mass, "Sourced mass", b.sourced_g + " g");
    pair(mass, "Yaw inertia", b.inertia_kg_m2.toPrecision(3) + " kg·m²");
  } else {
    const block = section("Assembly");
    pair(block, "Parts", parts.length);
    pair(block, "Open checks", info.checks.filter((c) => c.status === "manual").length);
    node(
      "p",
      b ? "Missing masses for " + b.missing.join(", ") : "This run has no balance study.",
      block,
    );
  }
  if (info.energy?.energy_wh) {
    const block = section("Motion estimate");
    pair(block, "Cycle", info.energy.duration_s + " s");
    pair(block, "Energy", info.energy.energy_wh.map((n) => (1000 * n).toFixed(3)).join("–") + " mWh");
    pair(block, "Peak speed", info.energy.peak_rpm.toFixed(1) + " rpm");
    node("p", "Uses a separate assumed mass and inertia.", block);
  }
}
const usd = (cents) => (cents == null ? "Unpriced" : "$" + (cents / 100).toFixed(2));
function showTab(next) {
  tab = next;
  for (const button of buttons("nav button"))
    button.setAttribute("aria-pressed", String(button.id === tab));
  get("panel").replaceChildren();
  get("inspector").scrollTop = 0;
  if (!info) return;
  if (tab === "assembly") return inspect();
  if (tab === "checks") {
    const ordered = [...info.checks].sort((a, b) => a.status.localeCompare(b.status));
    for (const check of ordered) {
      const block = section(check.id.replaceAll("_", " "));
      node(
        "p",
        check.status.toUpperCase() + " · " + check.detail,
        block,
        check.status === "manual" ? "warn" : check.status,
      );
    }
  } else {
    const cost = info.costs;
    const block = section("Known subtotal");
    if (!cost) return void node("p", "This run has no saved price estimate.", block);
    pair(block, "USD", usd(cost.known_subtotal_cents));
    node("p", cost.basis, block);
    const list = section("Component costs");
    for (const row of cost.lines) pair(list, row.name, usd(row.extended_cents));
  }
}
function select(id) {
  selected = id;
  view.highlight(id);
  visibility();
  showTab("assembly");
}
function visibility() {
  for (const m of parts) {
    m.row.classList.toggle("selected", selected === m.id);
    m.row.classList.toggle("off", !m.input.checked);
    m.eye.setAttribute("aria-label", (m.input.checked ? "Hide " : "Show ") + m.name);
    m.eye.title = m.eye.getAttribute("aria-label");
  }
  view.redraw();
}
function pane(name) {
  document.body.dataset.pane = name;
  for (const btn of buttons("footer button"))
    btn.setAttribute("aria-pressed", String(btn.dataset.pane === name));
}
for (const btn of buttons("footer button")) btn.onclick = () => pane(btn.dataset.pane);
for (const btn of buttons("nav button")) btn.onclick = () => showTab(btn.id);
get("all").onclick = () => {
  for (const m of parts) m.input.checked = true;
  select(null);
  view.fit();
};
function listParts() {
  get("parts").replaceChildren();
  get("count").textContent = String(parts.length);
  for (const m of parts) {
    m.row = node("div", "", get("parts"), "part");
    const button = node("button", "", m.row);
    node("i", "", button).style.backgroundColor = m.color;
    node("span", m.name, button);
    button.title = m.name;
    button.onclick = () => {
      if (!m.input.checked) {
        m.input.checked = true;
        view.fit();
      }
      select(m.id);
      pane("inspector");
    };
    m.eye = node("button", "", m.row);
    m.eye.innerHTML =
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M2 12Q12 -2 22 12Q12 26 2 12Z"/><circle cx="12" cy="12" r="3"/></svg>';
    m.eye.onclick = () => {
      m.input.checked = !m.input.checked;
      if (m.input.checked) view.fit();
      visibility();
    };
  }
}
async function read(route) {
  const res = await fetch(route);
  if (!res.ok) throw new Error("Artifact missing or changed. Rebuild and reopen Studio.");
  return res.json();
}
async function load() {
  const n = ++request;
  const id = /** @type {HTMLSelectElement} */ (get("runs")).value;
  const message = get("message");
  message.hidden = false;
  message.textContent = "Reading assembly…";
  get("files").replaceChildren();
  document.querySelector("canvas").style.visibility = "hidden";
  for (const key of ["intent", "parts", "panel", "name", "size", "status", "count"])
    get(key).replaceChildren();
  info = null;
  parts = [];
  try {
    const [summary, model] = await Promise.all([read(id + "/summary"), read(id + "/model")]);
    if (n !== request) return;
    info = summary;
    selected = null;
    parts = view.load(model);
    get("name").textContent = model.name;
    document.title = model.name + " · Mango Studio";
    get("intent").textContent = info.intent;
    get("size").textContent = model.size.join(" × ") + " mm";
    get("status").textContent =
      "Review · " + info.checks.filter((c) => c.status === "manual").length + " open";
    for (const file of [...info.downloads, "manifest.json"]) {
      const link = node("a", file, get("files"));
      link.href = id + "/" + file;
      link.download = file;
    }
    listParts();
    visibility();
    showTab(tab);
    document.querySelector("canvas").style.visibility = "visible";
    message.hidden = true;
  } catch (error) {
    if (n === request) message.textContent = error.message;
  }
}
try {
  const runs = await read("runs");
  for (const run of runs) {
    const option = node("option", "Run " + run.id, get("runs"));
    option.value = run.id;
    option.title = run.candidate;
  }
  get("runs").onchange = load;
  await load();
} catch (error) {
  get("message").textContent = error.message;
}
