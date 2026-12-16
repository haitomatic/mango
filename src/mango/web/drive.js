import { button } from "./elements.js";

/** What a motor pair trades against the current one. */
function motorNote(motor, active) {
  const rated = motor.rpm + " rpm unloaded at " + motor.voltage + " V.";
  if (motor === active) return "Current pair. " + rated;
  return (motor.ratio > active.ratio ? "Lower speed, more torque. " : "Higher speed, less torque. ") + rated;
}

/** What a board is like, for the reviewer choosing it. */
function boardNote(board) {
  const [width, depth] = board.step_mm;
  return width + " × " + depth + " mm. " + (board.logic_v
    ? "Uses a separate 3.3 V supply for direction and speed control."
    : "Uses two inputs per motor without a separate logic supply.");
}

// Only the local Doodle Drive adapter offers a matched pair of interchangeable motors.
/** @param {(number:string) => Promise<Proposal|null>} [propose] */
export function motorView(summary, choices, change, previous = null, propose = null, preferred = "") {
  const drive = summary.drive;
  const active = choices.find(motor => motor.number === drive.number);
  return {
    title: previous ? "Pololu " + previous.drive.number + " → " + drive.number : "Drive motors",
    render(body) {
      const panel = document.createElement("section");
      panel.className = "motor-picker";
      body.append(panel);
      const options = document.createElement("div");
      options.className = "motor-options";
      panel.append(options);
      const description = document.createElement("p");
      description.setAttribute("role", "status");
      const check = document.createElement("p");
      check.className = "check";
      check.setAttribute("aria-live", "polite");
      let asked = 0;
      const apply = document.createElement("button");
      apply.className = "primary";
      apply.textContent = "Change both motors";
      const source = document.createElement("a");
      source.className = "file";
      source.target = "_blank";
      source.rel = "noopener noreferrer";
      source.textContent = "Manufacturer specifications";
      const controls = choices.map(motor => {
        const control = document.createElement("button");
        control.textContent = "Pololu " + motor.number;
        control.onclick = () => select(motor);
        options.append(control);
        return control;
      });
      function select(motor) {
        controls.forEach((button, i) => button.setAttribute("aria-pressed", String(choices[i] === motor)));
        source.href = motor.specs;
        apply.hidden = motor === active;
        apply.disabled = false;
        description.textContent = motorNote(motor, active);
        apply.onclick = () => {
          apply.disabled = true;
          change(motor.number, summary);
        };
        check.textContent = "";
        const ask = ++asked;
        if (motor === active || !propose) return;
        apply.disabled = true;
        check.textContent = "Checking the motors…";
        propose(motor.number).then(result => {
          if (ask === asked) settle(result, summary, check, apply);
        });
      }
      panel.append(description, check, apply);
      select(choices.find(m => m.number === preferred) ?? active);

      const details = document.createElement("section");
      body.append(details);
      const heading = document.createElement("h3");
      details.append(heading);
      function row(label, file = "") {
        const line = document.createElement("div");
        line.className = "pair";
        const text = document.createElement("span");
        text.textContent = label;
        const result = document.createElement("b");
        line.append(text, result);
        details.append(line);
        if (file && summary.downloads.includes(file)) {
          const link = document.createElement("a");
          link.href = summary.decision.run + "/" + file;
          link.download = file;
          link.className = "drive-file";
          link.setAttribute("aria-label", "Download " + label.toLowerCase() + " CSV");
          text.replaceWith(link);
          link.append(text);
        }
        return result;
      }
      row("Parts list", "quantities.csv").textContent = drive.quantity + " × Pololu " + drive.number;
      row("Wiring", "connections.csv").textContent = drive.nets + " nets checked";
      const counts = row("Counts per turn");
      const forward = row("Forward counts");
      const cycle = data => data?.energy?.energy_wh?.map(n => (n * 1000).toFixed(2)).join("–");
      const energy = cycle(summary) ? row("Estimated mWh per square") : null;
      const delta = (before, now) => before != null && before !== now ? before + " → " + now : String(now);
      function show(before) {
        heading.textContent = before ? "Pololu " + before.drive.number + " → " + drive.number : "This version";
        counts.textContent = delta(before?.drive.counts, drive.counts);
        forward.textContent = delta(before?.drive.forward, drive.forward);
        if (energy) energy.textContent = delta(cycle(before), cycle(summary));
      }
      show(previous);
      const index = summary.history.findIndex(item => item.id === summary.decision.run);
      const earlier = index >= 0 && summary.history[index + 1];
      if (!previous && earlier) {
        fetch(earlier.id + "/summary").then(response => response.ok ? response.json() : null)
          .then(data => {
            if (data?.drive && data.candidate === earlier.candidate && data.drive.number !== drive.number) show(data);
          }).catch(() => {}); // Keep the current measurements when the earlier evidence is unavailable.
      }
      const path = summary.decision.checks.find(check => check.id === "motion_path");
      if (path) {
        const report = document.createElement("p");
        report.textContent = path.detail;
        details.append(report);
      }
      panel.append(source);
    },
  };
}

/** @typedef {{id:string, status:string, requirement:string|null, evidence:string, detail:string}} Finding */
/** @typedef {{base:string, status:string, first:Finding|null, findings:Finding[], changes:{net:string}[],
 *   alternative:string|null, scale?:{before:number|null, after:number}}} Proposal */

/** What a ready proposal changes, and what only the rebuild or a person can settle. */
function consequence(/** @type {Proposal} */ result) {
  const passed = result.findings.filter(f => f.status === "pass").length;
  const open = result.findings.filter(f => f.status === "unavailable").map(f => f.id.replace(/_/g, " "));
  const nets = result.changes.length;
  const scale = result.scale && result.scale.before !== result.scale.after
    ? " Encoder counts per wheel turn change from " + result.scale.before + " to " + result.scale.after + "." : "";
  return "Fits. " + passed + " checks pass before the rebuild"
    + (nets ? " and " + nets + (nets === 1 ? " net changes." : " nets change.") : ".") + scale
    + (open.length ? " Not yet checked: " + open.join(", ") + "." : "");
}

/**
 * Show a pre-build check beside its Change button. Only a ready check for the version on screen enables it.
 * A check made against a newer version offers to open that version instead.
 * @param {Proposal|null} result @param {HTMLElement} check @param {HTMLButtonElement} apply
 * @param {(run:string) => void} [open]
 */
function settle(result, summary, check, apply, open) {
  if (!result) {
    check.textContent = "Couldn’t check this part. Reopen Studio and try again.";
    return;
  }
  if (result.base !== summary.candidate) {
    const newest = result.base.split("-")[0];
    check.textContent = "Changes start from the newest version, run " + newest + ".";
    if (!open) return;
    apply.textContent = "Open run " + newest;
    apply.disabled = false;
    apply.onclick = () => open(newest);
    return;
  }
  if (result.status === "ready") {
    check.textContent = consequence(result);
    apply.disabled = false;
    return;
  }
  apply.hidden = true;
  check.textContent = "Can’t change. " + result.first.detail;
}

/**
 * The other parts that fit where the selected one is, each with its pre-build check and one Change button.
 * @param {"driver"|"motor"} part
 * @param {(number:string) => Promise<Proposal|null>} propose
 * @param {(run:string) => void} open
 */
export function offerChange(parent, summary, part, choices, propose, change, open, installed = "") {
  const current = installed || (part === "driver" ? summary.drive.driver : summary.drive.number);
  const active = choices.find(choice => choice.number === current);
  for (const choice of choices.filter(item => item !== active)) {
    const row = document.createElement("section");
    row.className = "swap";
    row.innerHTML = `<h3></h3><p></p><p class="check" aria-live="polite"></p><button class="primary"></button>`;
    parent.append(row);
    row.querySelector("h3").textContent = "Pololu " + choice.number;
    row.querySelector("p").textContent = installed
      ? "Replaces Pololu " + current + ". " + choice.step_mm.slice(0, 2).join(" × ") + " mm."
      : part === "driver" ? boardNote(choice) : motorNote(choice, active);
    const check = /** @type {HTMLElement} */ (row.querySelector(".check"));
    const apply = row.querySelector("button");
    apply.textContent = part === "driver" ? "Change to Pololu " + choice.number : "Change both motors";
    apply.onclick = () => {
      apply.disabled = true;
      change(choice.number, summary, part);
    };
    apply.disabled = true;
    check.textContent = part === "driver" ? "Checking the fit…" : "Checking the motors…";
    propose(choice.number).then(result => {
      settle(result, summary, check, apply, open);
      if (installed && result?.status === "ready" && result.base === summary.candidate)
        check.textContent = result.changes.length ? "Wiring updates automatically." : "Wiring stays the same.";
    });
  }
}

// A preview changes only the picker. Publishing the choice requires the displayed candidate.
// propose checks a board against the newest reviewed run before anything is rebuilt.
/** @param {(number:string) => Promise<Proposal|null>} [propose] */
export function driverView(summary, boards, change, compare, previous = null, propose = null, preferred = "") {
  const current = summary.drive.driver;
  const earlier = summary.history.findIndex(row => row.id === summary.decision.run) + 1;
  return {
    title: previous ? "Pololu " + previous.drive.driver + " → " + current : "Motor driver",
    render(body) {
      const panel = document.createElement("section");
      panel.className = "motor-picker";
      panel.innerHTML = `
        <div class="motor-options"></div>
        <p role="status"></p>
        <p class="check" aria-live="polite"></p>
        <button class="primary" hidden>Change driver</button>
        <button class="alternative" hidden></button>
        <a class="file" target="_blank" rel="noopener noreferrer">Manufacturer specifications</a>`;
      body.append(panel);
      const apply = /** @type {HTMLButtonElement} */ (panel.querySelector(".primary"));
      const check = /** @type {HTMLElement} */ (panel.querySelector(".check"));
      const alternative = /** @type {HTMLButtonElement} */ (panel.querySelector(".alternative"));
      let asked = 0;
      const options = panel.querySelector(".motor-options");
      const controls = boards.map(board => {
        const button = document.createElement("button");
        button.textContent = "Pololu " + board.number;
        button.onclick = () => select(board);
        options.append(button);
        return button;
      });
      function select(board) {
        controls.forEach((button, i) => button.setAttribute("aria-pressed", String(boards[i] === board)));
        const selected = board.number === current;
        panel.querySelector("p").textContent = (selected ? "Current board. " : "Recenter on the deck. ")
          + boardNote(board);
        panel.querySelector("a").href = board.specs;
        apply.hidden = selected;
        apply.disabled = false;
        apply.onclick = () => {
          apply.disabled = true;
          change(board.number, summary, "driver");
        };
        check.textContent = "";
        alternative.hidden = true;
        const ask = ++asked;
        if (selected || !propose) return;
        apply.disabled = true;
        check.textContent = "Checking the fit…";
        propose(board.number).then(result => {
          if (ask !== asked) return;
          settle(result, summary, check, apply);
          if (result?.status !== "blocked" || result.base !== summary.candidate) return;
          // Blocked before the rebuild: offer only a board that passes every check.
          const other = boards.find(item => item.number === result.alternative);
          if (other) {
            alternative.hidden = false;
            alternative.textContent = "Try Pololu " + other.number;
            alternative.onclick = () => select(other);
          }
        });
      }
      select(boards.find(board => board.number === (preferred || current)));
      const result = document.createElement("section");
      result.innerHTML = `
        <h3></h3><p></p>
        <details><summary>Pin assignments</summary></details>
        <a class="file" download="connections.csv">Download wiring</a>`;
      body.append(result);
      result.querySelector("h3").textContent = previous
        ? "Pololu " + previous.drive.driver + " → " + current : "Current wiring";
      result.querySelector("p").textContent = summary.drive.nets + " nets checked. "
        + (summary.decision.checks.find(row => row.id === "motion_path")?.detail || "");
      const details = result.querySelector("details");
      for (const [pin, destination] of summary.drive.pins) {
        const row = document.createElement("div");
        row.className = "pair";
        row.textContent = pin;
        const value = document.createElement("b");
        value.textContent = destination;
        row.append(value);
        details.append(row);
      }
      result.querySelector("a").href = summary.decision.run + "/connections.csv";
      if (earlier && summary.history[earlier]) {
        const button = document.createElement("button");
        button.className = "wide";
        button.textContent = "Compare in 3D";
        button.onclick = () => compare("driver", summary.decision.run);
        result.append(button);
      }
    },
  };
}

export function renderPartSearch(body, drive, motors, drivers, select) {
  const form = document.createElement("form");
  form.className = "part-search";
  form.innerHTML = `<input type="search" aria-label="Find a replacement part" maxlength="100" required>
    <button type="submit">Check</button><div role="status"></div>`;
  body.append(form);
  const field = form.querySelector("input");
  const example = motors.find(m => m.number !== drive.number);
  field.placeholder = example ? "Try Pololu " + example.number : "Find a part";
  const results = form.querySelector("div");
  field.oninput = () => results.replaceChildren();
  function preview(match) {
    // Back should return to search, even if the temporary choice buttons are gone.
    field.focus({ preventScroll: true });
    select(match);
  }
  form.onsubmit = event => {
    event.preventDefault();
    const matches = partRequests(field.value, drive, motors, drivers);
    if (matches.length === 1) return preview(matches[0]);
    results.textContent = matches.length ? "Which part?" : "No match. Try a part number or choose below.";
    for (const match of matches) {
      const label = match.part === "driver" ? "Driver" : "Both motors";
      button(label + " · Pololu " + match.number, results, () => preview(match), "wide").type = "button";
    }
  };
}

// Match only supported requests. Never discard extra constraints or pick a part by catalog order.
export function partRequests(text, drive, motors, drivers) {
  const query = text.toLowerCase().trim().replace(/[.?!]$/, "").replace(/\s+/g, " ")
    .replace(/^(?:please )?(?:use|try|change|switch|swap|replace|show|fit) /, "")
    .replace(/^(?:to |for )?(?:a |the )?/, "")
    .replace(/^motor driver/, "driver").replace(/^board/, "driver");
  const all = [
    ...motors.map(m => ({ part: "motor", number: m.number })),
    ...drivers.map(d => ({ part: "driver", number: d.number })),
  ];
  const exact = /^(?:(motors?|driver) (?:(?:to|with|for) )?)?(?:pololu )?#?(\d+)$/.exec(query);
  if (exact) return all.filter(item => item.number === exact[2] && (!exact[1] || exact[1].startsWith(item.part)));
  const active = motors.find(m => m.number === drive.number);
  if (active && /^(faster|slower) motors?$/.test(query)) {
    const direction = query.startsWith("faster") ? 1 : -1;
    return motors.filter(m => direction * (m.rpm - active.rpm) > 0)
      .map(m => ({ part: "motor", number: m.number }));
  }
  const current = drivers.find(d => d.number === drive.driver);
  if (current && /^smaller (?:motor driver|driver|board)$/.test(query)) {
    return drivers.filter(d => d.step_mm.every((v, i) => v <= current.step_mm[i])
      && d.step_mm.some((v, i) => v < current.step_mm[i]))
      .map(d => ({ part: "driver", number: d.number }));
  }
  const generic = /^(?:different |another )?(motors?|driver|part)$/.exec(query);
  return generic ? all.filter(item => (generic[1] === "part" || generic[1].startsWith(item.part))
    && item.number !== (item.part === "driver" ? drive.driver : drive.number)) : [];
}
