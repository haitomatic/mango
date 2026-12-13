// Only the local Doodle Drive adapter offers a matched pair of interchangeable motors.
export function motorView(summary, choices, change, previous = null) {
  const drive = summary.drive;
  const active = choices.find(motor => motor.number === drive.number);
  return {
    title: previous ? "Motors updated" : "Drive motors",
    render(body) {
      const panel = document.createElement("section");
      panel.className = "motor-picker";
      body.append(panel);
      const options = document.createElement("div");
      options.className = "motor-options";
      panel.append(options);
      const description = document.createElement("p");
      description.setAttribute("role", "status");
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
        const rated = motor.rpm + " rpm unloaded at " + motor.voltage + " V.";
        const tradeoff = motor.ratio > active.ratio ? "Lower speed, more torque." : "Higher speed, less torque.";
        description.textContent = motor === active
          ? "Current pair. " + rated
          : tradeoff + " " + rated + " Same housing and wiring.";
        apply.onclick = () => {
          apply.disabled = true;
          change(motor.number, summary);
        };
      }
      panel.append(description, apply);
      select(active);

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

// A preview changes only the picker. Publishing the choice requires the displayed candidate.
export function driverView(summary, boards, change, compare, previous = null) {
  const current = summary.drive.driver;
  const earlier = summary.history.findIndex(row => row.id === summary.decision.run) + 1;
  return {
    title: previous ? "Driver updated" : "Motor driver",
    render(body) {
      const panel = document.createElement("section");
      panel.className = "motor-picker";
      panel.innerHTML = `
        <div class="motor-options"></div>
        <p role="status"></p>
        <button class="primary" hidden>Change driver</button>
        <a class="file" target="_blank" rel="noopener noreferrer">Manufacturer specifications</a>`;
      body.append(panel);
      const apply = /** @type {HTMLButtonElement} */ (panel.querySelector(".primary"));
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
        const [width, depth] = board.step_mm;
        const selected = board.number === current;
        const wiring = board.logic_v
          ? "Uses a separate 3.3 V supply for direction and speed control."
          : "Uses two inputs per motor without a separate logic supply.";
        panel.querySelector("p").textContent = (selected ? "Current board. " : "Recenter on the deck. ")
          + width + " × " + depth + " mm. " + wiring;
        panel.querySelector("a").href = board.specs;
        apply.hidden = selected;
        apply.onclick = () => {
          apply.disabled = true;
          change(board.number, summary, "driver");
        };
      }
      select(boards.find(board => board.number === current));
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
