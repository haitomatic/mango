// Selection, visibility, camera isolation and toolbar state belong to the
// current assembly. The panel contents can change without resetting its camera.
export function createInspection({ get, canvas, view, panels, named, say }) {
  const page = canvas.ownerDocument.body;
  let inspecting = false, selected = null, isolated = null, tool = "";
  let views = null;
  const parts = new Map();

  function bind(meshes, next) {
    parts.clear();
    for (const mesh of meshes) parts.set(mesh.id, mesh);
    views = next;
  }

  function enter(from) {
    inspecting = true;
    page.dataset.mode = "inspect";
    get("viewbar").hidden = false;
    get("result").hidden = true;
    const opener = from === canvas ? canvas : get("actions").querySelector("[data-action=inspect]") ?? from;
    panels.start(selected ? views.partView(selected) : views.partsView(), opener);
  }

  function leave() {
    inspecting = false;
    page.dataset.mode = "";
    menu(false);
    if (tool) done();
    get("viewbar").hidden = true;
    if (isolated) showAll();
    selected = null;
    highlight();
    panels.dismiss();
    get("context").textContent = "";
    get("result").hidden = false;
    (get("actions").querySelector("[data-action=inspect]") ?? canvas).focus();
  }

  function clear() {
    if (inspecting) leave();
    else if (panels.open) panels.close();
    selected = isolated = views = null;
    parts.clear();
  }

  function highlight() {
    view.highlight(selected ? [selected] : []);
  }

  function select(id, fromList = false) {
    const part = parts.get(id);
    if (id && !part) return;
    if (part && !part.input.checked) {
      if (isolated) isolate(part);
      else {
        part.input.checked = true;
        view.redraw();
      }
    }
    selected = id;
    highlight();
    say(id ? "Selected " + named(id) : "Selection cleared");
    if (!id) return;
    if (!inspecting) return enter(canvas);
    if (fromList) panels.push(views.partView(id));
    else panels.start(views.partView(id), panels.opener ?? canvas);
  }

  function isolate(part) {
    isolated ??= view.save();
    for (const mesh of parts.values()) mesh.input.checked = mesh === part;
    view.fit();
    say("Showing only " + part.name);
  }

  function showAll() {
    for (const mesh of parts.values()) mesh.input.checked = true;
    if (isolated) view.restore(isolated);
    isolated = null;
    view.redraw();
  }

  function toggle(part) {
    part.input.checked = !part.input.checked;
    view.redraw();
  }

  function escape() {
    if (tool) done();
    else if (!get("menu").hidden) menu(false);
    else if (panels.open) panels.back();
    else if (inspecting) leave();
    else if (selected) select(null);
    else return false;
    return true;
  }

  // Motion can be opened from a part's evidence as well as the result card.
  function suspend() {
    const restore = panels.suspend();
    if (inspecting) {
      menu(false);
      get("viewbar").hidden = get("setting").hidden = true;
    }
    return () => {
      if (inspecting) {
        page.dataset.mode = "inspect";
        get("viewbar").hidden = Boolean(tool);
        get("setting").hidden = !tool;
        get("result").hidden = true;
      }
      restore();
    };
  }

  function refresh() {
    get("result").hidden = true;
    if (panels.open) panels.start(selected ? views.partView(selected) : views.partsView(), canvas);
  }

  get("fit").onclick = () => view.fit();
  get("partlist").onclick = (e) => panels.start(views.partsView(), /** @type {HTMLElement} */ (e.currentTarget));
  get("leave").onclick = leave;
  get("tools").onclick = () => menu(get("menu").hidden);
  function menu(open) {
    get("menu").hidden = !open;
    get("tools").setAttribute("aria-expanded", String(open));
    if (open) /** @type {HTMLElement} */ (get("menu").querySelector("button")).focus();
  }
  for (const item of /** @type {NodeListOf<HTMLButtonElement>} */ (get("menu").querySelectorAll("button"))) {
    item.onclick = () => {
      const key = item.dataset.tool;
      if (key === "reset") view.reset();
      if (key === "top") view.top();
      if (key === "in") return view.zoom(1.2);
      if (key === "out") return view.zoom(1 / 1.2);
      menu(false);
      if (key === "explode" || key === "section") return setting(key);
      get("tools").focus();
    };
  }
  // A tool replaces the menu with its one parameter and Done. The cut position shows only while slicing.
  function setting(key) {
    tool = key;
    const amount = /** @type {HTMLInputElement} */ (get("amount"));
    const section = key === "section";
    get("amount-label").textContent = section ? "Section along X" : "Explode";
    amount.min = section ? "-50" : "0";
    amount.max = section ? "50" : "100";
    amount.value = String(section ? (view.cut ?? 0) : Math.round(view.spread * 100) || 100);
    function update() {
      const value = Number(amount.value);
      if (section) view.section(value);
      else view.explode(value / 100);
      get("amount-value").textContent = value + "%";
    }
    amount.oninput = update;
    update();
    get("viewbar").hidden = true;
    get("setting").hidden = false;
    amount.focus();
  }
  function done() {
    if (tool === "section") view.section(null);
    tool = "";
    get("setting").hidden = true;
    get("viewbar").hidden = !inspecting;
    get("tools").focus();
  }
  get("done").onclick = done;


  return {
    bind, clear, enter, leave, refresh, suspend, escape, highlight, select, isolate, showAll, toggle,
    get active() { return inspecting; },
    get selected() { return selected; },
    get isolated() { return Boolean(isolated); },
    camera: () => isolated ?? view.save(),
    part: id => parts.get(id),
  };
}
