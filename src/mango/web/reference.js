// Coordinates are fractions of the oriented image, independent of the viewport.
export function calibrate([width, height], [a, b], distance, unit) {
  const pixels = Math.hypot((b.x - a.x) * width, (b.y - a.y) * height);
  const mm = Number(distance) * ({ mm: 1, cm: 10, in: 25.4 })[unit];
  if (!(pixels >= 1 && mm > 0 && Number.isFinite(mm))) return null;
  const size = [width * mm / pixels, height * mm / pixels];
  return size.every(v => v > 0 && Number.isFinite(v)) ? size : null;
}

const clamp = v => Math.min(1, Math.max(0, v));
const format = size => size.map(v => Number(v.toPrecision(5))).join(" × ") + " mm";

async function digest(file) {
  const hash = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
  return Array.from(new Uint8Array(hash), n => n.toString(16).padStart(2, "0")).join("");
}

function ruler(stage, changed) {
  const pins = [...stage.querySelectorAll("button")];
  const points = pins.map((_, i) => ({ x: i, y: 0.5 }));
  const line = stage.querySelector("line");
  function draw() {
    points.forEach(({x, y}, i) => {
      pins[i].style.left = x * 100 + "%";
      pins[i].style.top = y * 100 + "%";
      line.setAttribute("x" + (i + 1), x * 100 + "%");
      line.setAttribute("y" + (i + 1), y * 100 + "%");
    });
    changed();
  }
  pins.forEach((pin, i) => {
    pin.onpointerdown = event => pin.setPointerCapture(event.pointerId);
    pin.onpointermove = event => {
      if (!pin.hasPointerCapture(event.pointerId)) return;
      const box = stage.getBoundingClientRect();
      points[i] = {x: clamp((event.clientX - box.left) / box.width), y: clamp((event.clientY - box.top) / box.height)};
      draw();
    };
    pin.onkeydown = event => {
      const delta = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]}[event.key];
      if (!delta) return;
      event.preventDefault();
      const step = event.shiftKey ? 0.1 : 0.01;
      points[i].x = clamp(points[i].x + delta[0] * step);
      points[i].y = clamp(points[i].y + delta[1] * step);
      draw();
    };
  });
  return { points, reset() { points.splice(0, 2, {x: 0, y: .5}, {x: 1, y: .5}); draw(); } };
}

export function matchingMeasurements(records, prompt) {
  const lines = prompt.split("\n");
  return records.filter(record => lines.filter(line => line === record.line).length === 1);
}

export function referenceTool(input, token, remember) {
  const attach = document.createElement("button");
  attach.type = "button";
  attach.id = "reference";
  attach.hidden = true;
  input.before(attach);
  const picker = document.createElement("input");
  picker.type = "file";
  picker.accept = ".png,.jpg,.jpeg,.step,.stp";
  picker.hidden = true;
  const dialog = document.createElement("dialog");
  dialog.id = "measure";
  dialog.setAttribute("aria-label", "Local reference");
  dialog.innerHTML = `
    <div class="measure-actions"><b>Local reference</b><button aria-label="Close">×</button></div>
    <div class="stage" hidden>
      <canvas></canvas><svg aria-hidden="true"><line stroke="#ffad16" stroke-width="2"/></svg>
      <button aria-label="Start point" title="Drag or use arrow keys"></button>
      <button aria-label="End point" title="Drag or use arrow keys"></button>
    </div>
    <div class="distance" hidden>
      <label for="span-length">Distance between points</label>
      <input id="span-length" type="number" min="0" step="any" placeholder="120">
      <select aria-label="Units"><option>mm</option><option>cm</option><option>in</option></select>
    </div>
    <p role="status"></p>
    <input class="meaning" maxlength="120" placeholder="What does it show?" aria-label="Reference meaning">
    <small>Only the text goes to your provider. The file stays local.</small>
    <label class="keep"><input type="checkbox"> Save measurements and file fingerprint in the project and ZIP</label>
    <div class="measure-actions"><button class="remove">Remove</button><button class="primary">Add to prompt</button></div>`;
  document.body.append(picker, dialog);
  const find = selector => dialog.querySelector(selector);
  const stage = find(".stage"), canvas = find("canvas"), status = find("p");
  const length = find("#span-length"), unit = find("select"), meaning = find(".meaning");
  const add = find(".primary"), remove = find(".remove");
  const keep = find(".keep input");
  let file, record, text;
  const measure = ruler(stage, update);

  function update() {
    if (!record) return;
    const size = record.bounds_mm || calibrate(record.pixels, measure.points, length.value, unit.value);
    const label = record.pixels ? "Image span" : "Outer dimensions";
    status.textContent = size ? label + " · " + format(size) : "Drag the points to a known distance and enter its length.";
    text = size && meaning.value.trim() ? meaning.value.trim() + " (" + label.toLowerCase() + " " + format(size) + ")." : "";
    add.disabled = !text;
  }
  function clear() {
    file = record = null;
    picker.value = length.value = meaning.value = "";
    unit.value = "mm";
    keep.checked = false;
    canvas.width = canvas.height = 0;
    stage.hidden = find(".distance").hidden = true;
    attach.textContent = "+";
    attach.title = "Measure a local reference";
    attach.setAttribute("aria-label", attach.title);
    add.disabled = true;
  }
  clear();
  dialog.oninput = update;
  find("[aria-label=Close]").onclick = () => dialog.close();
  remove.onclick = () => { clear(); dialog.close(); input.focus(); };
  attach.onclick = () => file ? dialog.showModal() : picker.click();
  picker.onchange = async () => {
    const selected = picker.files[0];
    if (!selected) return;
    file = selected;
    attach.textContent = "↔";
    attach.title = "Edit local reference";
    attach.setAttribute("aria-label", attach.title);
    status.textContent = "Checking file…";
    dialog.showModal();
    try {
      const ext = selected.name.split(".").pop().toLowerCase();
      const kind = {png:"png", jpeg:"jpeg", jpg:"jpeg", stp:"step", step:"step"}[ext];
      if (!kind || selected.size > 64 * 1024 * 1024) throw Error();
      const response = await fetch("jobs/reference/" + kind, {
        method: "POST", body: selected,
        headers: {"Content-Type":"application/octet-stream", "X-Mango-Token": token()},
      });
      if (!response.ok) throw Error();
      const result = await response.json();
      if (file !== selected) return;
      if (result.pixels) {
        const image = await createImageBitmap(selected);
        try {
          if (file !== selected) return;
          if (image.width !== result.pixels[0] || image.height !== result.pixels[1]) throw Error();
          const ratio = Math.min(1, 1400 / Math.max(image.width, image.height));
          canvas.width = Math.max(1, Math.round(image.width * ratio));
          canvas.height = Math.max(1, Math.round(image.height * ratio));
          canvas.getContext("2d").drawImage(image, 0, 0, canvas.width, canvas.height);
          stage.style.aspectRatio = image.width + " / " + image.height;
          stage.style.width = "min(100%, " + (36 * image.width / image.height) + "dvh)";
          stage.hidden = find(".distance").hidden = false;
        } finally { image.close(); }
      }
      record = result;
      measure.reset();
    } catch {
      if (file === selected) status.textContent = "Couldn’t read this file. Remove it and choose a PNG, JPEG or STEP up to 64 MiB.";
    }
  };
  add.onclick = async () => {
    const source = file;
    add.disabled = true;
    try {
      const hash = await digest(source);
      if (file !== source) return;
      if (hash !== record.sha256) throw Error();
      update();
      if (!text) return;
      const draft = [input.value.trimEnd(), text].filter(Boolean).join("\n");
      if (draft.length > input.maxLength) {
        status.textContent = "Shorten your prompt first.";
        return;
      }
      if (keep.checked) {
        const item = {...record.receipt, line: text, meaning: meaning.value.trim()};
        if (record.pixels) item.calibration = {
          points: measure.points.map(({x, y}) => ({x, y})), length: Number(length.value), unit: unit.value,
        };
        if (!remember(item)) {
          status.textContent = "Use a distinct description and up to eight measurements per request.";
          return;
        }
      }
      input.value = draft;
      input.dispatchEvent(new Event("input"));
      clear();
      dialog.close();
      input.focus();
    } catch {
      if (file === source) status.textContent = "The file changed. Remove it and choose it again.";
    }
  };
  return attach;
}
