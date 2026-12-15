import { dimensions } from "./dimensions.js";
import { button, get, human, mark, massPair, node, pair, usd } from "./elements.js";
import { doodleQuestions, releaseAction } from "./release.js";

/** @typedef {import("./panels.js").View} View */

export function simpleReview(info) {
  return ["ready", "approved"].includes(info.decision.state) && !info.decision.counts.fail;
}

export function overview(info, demo) {
  const d = info.decision;
  if (d.checks.some(row => row.id === "motion_path" && row.status === "pass"))
    return demo ? "Doodle traced the square in simulation." : "The robot followed its planned path in simulation.";
  if (d.counts.manual) return "Some checks still need a person.";
  if (!d.counts.pass) return "Open Review to see what’s been checked.";
  return "The automatic checks passed.";
}

// Preserve requirement order, with failing checks first inside each group.
// Older projects may still reference a requirement missing from the saved list.
export function checkGroups(info) {
  const groups = new Map(info.requirements.map(r => [r.id, { title: r.id + " · " + r.text, rows: [] }]));
  const other = { title: "Other checks", rows: [] };
  for (const row of info.decision.checks) (groups.get(row.requirement) ?? other).rows.push(row);
  const rank = { fail: 0, manual: 1, pass: 2 };
  const visible = [...groups.values(), other].filter(group => group.rows.length);
  for (const { rows } of visible) rows.sort((a, b) => (rank[a.status] ?? 3) - (rank[b.status] ?? 3));
  return visible;
}

// A selected version can be older than the latest reviewable design.
export function historyRows(info) {
  const rows = info.history.map(row => ({
    id: row.id,
    note: (row.current ? "Latest" : "Previous revision") + (row.approved ? " · Approved" : ""),
  }));
  for (const { id } of info.attempts ?? []) rows.push({ id, note: "Failed · not reviewable" });
  return rows.sort((a, b) => Number(b.id) - Number(a.id)).map(row => ({
    ...row, selected: row.id === info.decision.run,
  }));
}

// Each set of panels describes one published review. Capture the model and run
// together so an older panel can never pair its evidence with a newer candidate.
export function createReviewViews({
  review, parts, named, panels, read, switchRun, busy, drive,
  demo, play, refresh, highlight, inspect, correctable, correct,
}) {
  const { info, run, runs, origin } = review;
  const { start, push } = panels;

  function result({ change, undo, answered }) {
    const d = info.decision;
    const simple = simpleReview(info);
    get("headline").textContent = simple ? "Your 3D model is ready" : d.headline;
    const finding = d.finding;
    get("finding").hidden = simple || !finding;
    get("mark").replaceChildren();
    if (!simple && finding) {
      mark(finding.status, get("mark"));
      get("finding-title").textContent = finding.title + ".";
      get("finding-detail").textContent = finding.detail.split(/(?<=\.) /)[0];
    }
    const row = get("actions");
    row.replaceChildren();
    // A part change leads with what changed, Compare and Undo. Parts and files stay one step away.
    if (!simple) change = null;
    if (change) get("headline").textContent = change.title;
    d.actions.filter(action => !change || ["review", "inspect"].includes(action.id)).forEach((action, index) => {
      const handler = {
        review: (e) => start(reviewView(), e.currentTarget),
        inspect: (e) => inspect(e.currentTarget),
        export: (e) => start(exportView(), e.currentTarget),
        latest: () => switchRun(runs[0].id),
        // A failed run and the reviewable run name each other. Both open read-only.
        attempt: () => switchRun(action.run),
        reviewable: () => switchRun(action.run),
      }[action.id];
      const label = {
        inspect: "Explore parts", export: "Files", review: simple ? "Review" : action.label,
      }[action.id] || action.label;
      if (handler)
        button(label, row, handler, index || change || document.body.dataset.design ? "" : "primary").dataset.action =
          action.id;
    });
    // A failure of the request still open leads with a correction of the check that failed first.
    const first = finding && d.checks.filter((r) => r.status === "fail" && finding.checks.includes(r.id))
      .sort((a, b) => (a.at_s ?? Infinity) - (b.at_s ?? Infinity))[0];
    const part = first ? correctable(first.parts) : null;
    if (part) {
      const fix = button("Try correction", row, e => correct(e, first, part), "primary");
      fix.dataset.action = "correct";
      row.prepend(fix);
    }
    // A part change can be undone, failed or not: the rebuild returns to the part it replaced.
    if (undo && !busy()) {
      const item = button("Undo change", row, undo.action);
      item.title = `Rebuild with Pololu ${undo.from} again`;
      if (change) row.prepend(item);
    }
    if (change) {
      const compare = button("Compare", row, (e) => change.compare(e.currentTarget), "primary");
      compare.dataset.action = "compare";
      row.prepend(compare);
    }
    if (simple && answered) confirmFix(answered);
    get("revision").textContent = simple && runs.length === 1 && d.state === "ready" ? "" : d.revision;
    get("context").textContent = "";
    get("result").hidden = false;
  }

  function evidenceList(body, title, rows) {
    const block = node("section", "", body);
    node("h3", title, block);
    const list = node("div", "", block, "rows");
    list.dataset.rows = title;
    for (const row of rows) {
      const item = button("", list, () => push(evidenceView(row)));
      mark(row.status, item);
      node("span", human(row.id), item);
      if (row.shown) node("b", row.shown, item);
    }
  }
  /** @returns {View} */
  function evidenceView(row) {
    return {
      title: human(row.id),
      render(body) {
        const block = node("section", "", body);
        mark(row.status, block);
        node("p", row.detail, block);
        if (row.requirement) pair(block, "Requirement", row.requirement, row.requirement_text ?? "");
        if (row.shown) pair(block, "Observed", row.shown);
        if (fixed?.check === row.id)
          pair(block, "Before", fixed.before, "Run " + fixed.from + " · failed");
        pair(block, "Evidence", row.evidence);
        pair(block, "Revision", info.decision.revision.split(" · ")[0], info.candidate);
        if (row.parts.length) pair(block, "Parts", row.parts.map(named).join(", "));
        if (info.motion && row.at_s != null)
          button(`Show first failure, ${row.at_s.toFixed(3)} s`, block, (e) => play(e, row.at_s)).dataset.action = "failure";
        const part = row.status === "fail" ? correctable(row.parts) : null;
        if (part) {
          button("Try correction", block, e => correct(e, row, part)).dataset.action = "correct";
        }
        study(body, row.id);
        files(body, row.sources);
      },
    };
  }
  // The estimates behind the balance and energy checks, with the assumptions they rest on.
  function study(body, id) {
    const b = info.balance,
      e = info.energy;
    if (id === "static_balance" && b?.status === "estimate") {
      const block = node("section", "", body);
      node("h3", "Estimate", block);
      pair(block, "Support margin", b.margin_mm.toFixed(2) + " mm", "Lower bound " + b.margin_lower_mm.toFixed(2) + " mm");
      pair(block, "Scenario mass", b.total_g + " g", b.sourced_g + " g from records");
      pair(block, "Yaw inertia", b.inertia_kg_m2.toPrecision(3) + " kg·m²", "Estimated");
      node("p", b.model, block, "quiet");
    }
    if (id === "motion_energy" && e?.energy_wh) {
      const block = node("section", "", body);
      node("h3", "Estimate", block);
      pair(block, "Cycle", e.duration_s + " s");
      pair(block, "Energy per cycle", e.energy_wh.map((n) => (1000 * n).toFixed(3)).join("–") + " mWh", "Estimated");
      pair(block, "Peak wheel speed", e.peak_rpm.toFixed(1) + " rpm", "Simulated");
      if (e.repeat_runtime_h)
        pair(block, "Repeated cycles", e.repeat_runtime_h.map((n) => n.toFixed(1)).join("–") + " h",
          e.auxiliary_a != null ? `Assumes ${e.auxiliary_a} A auxiliary current` : "Estimated");
      node("p", "Uses its own assumed mass and inertia, separate from the balance study.", block, "quiet");
    }
  }
  function files(body, names) {
    const block = node("section", "", body);
    node("h3", "Supporting files", block);
    for (const name of names) {
      if (info.downloads.includes(name)) {
        const link = node("a", name, block, "file");
        link.href = run + "/" + name;
        link.download = name;
      } else node("p", name + (name.endsWith(".json") || name.endsWith(".csv") ? " · in the run folder" : ""), block, "file");
    }
  }

  /** @returns {View} */
  function reviewView() {
    if (!simpleReview(info)) return technicalView();
    return {
      title: "Review",
      render(body) {
        const block = node("section", "", body, "lead");
        node("h3", overview(info, demo), block);
        if (info.motion) button("Play motion", block, play, "primary").dataset.action = "motion";
        if (demo) {
          const questions = doodleQuestions(info);
          if (questions.length) {
            node("h3", "Still to check in real life", block);
            const list = node("ul", "", block);
            for (const question of questions) node("li", question, list);
          }
        } else if (info.decision.finding) {
          node("h3", info.decision.finding.title, block);
        }
        if (!busy()) releaseAction(body, info, push, refresh);
        const links = node("div", "", body, "rows");
        if (origin && info.candidate && !busy())
          button("Dimensions", links, () => dimensions(read, run, info.candidate, parts, null, "Assembly dimensions"));
        if (drive.canChangeMotors())
          button("Drive motors", links, drive.openMotors);
        if (drive.canChangeDriver()) button("Motor driver", links, drive.openDriver);
        if (info.costs) button("Estimated cost", links, () => push(costsView()));
        if (runs.length + (info.attempts?.length ?? 0) > 1) button("History", links, () => push(historyView()));
        if (info.decision.actions.some(action => action.id === "export"))
          button("Files", links, () => push(exportView()));
        button("Technical details", links, () => push(technicalView())).dataset.action = "details";
      },
    };
  }

  /** @returns {View} */
  function technicalView() {
    const d = info.decision;
    return {
      title: "Technical details",
      render(body) {
        const finding = d.finding;
        if (finding) {
          const block = node("section", "", body, "lead");
          mark(finding.status, block);
          node("h3", finding.title, block);
          node("p", finding.detail, block);
          if (finding.requirement) node("p", `${finding.requirement} · ${finding.requirement_text ?? ""}`, block, "quiet");
          if (finding.parts.length) node("p", "Parts: " + finding.parts.map(named).join(", "), block, "quiet");
          highlight(finding.parts.filter((id) => parts.some((m) => m.id === id)));
          const lead = finding.checks.length === 1 && finding.checks[0] === "static_balance" && info.balance;
          const replay = info.motion && (finding.at_s != null || finding.checks.includes("controller_verification"));
          if (replay) {
            const show = button("Show the failure", block, (e) => play(e, finding.at_s), "primary");
            show.dataset.action = "failure";
          }
          if (lead) button("Review mass inputs", block, () => push(massView()), "primary");
          else if (finding.checks.length) {
            const rows = d.checks.filter((row) => finding.checks.includes(row.id));
            const open = () => push(rows.length === 1 ? evidenceView(rows[0]) : groupView(finding));
            button("See evidence", block, open, replay ? "" : "primary");
          }
        }
        if (d.facts.length) evidenceList(body, "Results", d.facts);
        if (info.measurements?.length) {
          const section = node("section", "", body);
          const details = node("details", "", section);
          node("summary", "Reference measurements (" + info.measurements.length + ")", details);
          for (const item of info.measurements) {
            node("p", item.line, details);
            node("small", "Request " + item.turn + " · " + item.sha256.slice(0, 12), details);
          }
        }
        const more = node("section", "", body);
        node("h3", "More", more);
        const list = node("div", "", more, "rows");
        list.dataset.rows = "tasks";
        const counts = d.counts;
        /** @type {Array<[string,string,()=>View]>} */
        const tasks = [
          ["Checks", `${counts.fail} failed · ${counts.manual} open · ${counts.pass} passed`, checksView],
          ["Costs", info.costs ? costLine() : "No saved estimate", costsView],
          ["History", `${runs.length} reviewable run${runs.length === 1 ? "" : "s"}` +
            (info.attempts?.length ? ` · ${info.attempts.length} failed` : ""), historyView],
        ];
        for (const [title, note, make] of tasks) {
          const item = button("", list, () => push(make()));
          node("span", title, item);
          node("small", note, item);
        }
        if (info.motion) {
          const item = button("", list, play);
          item.dataset.action = "motion";
          node("span", "Motion", item);
          node("small", "Replay the saved simulation", item);
        }
        const note = node("p", "", body, "quiet");
        note.textContent = d.approval.allowed
          ? document.documentElement.dataset.workspace === "review"
            ? `Read-only review. To approve in the terminal: mango approve PROJECT ${info.candidate}.`
            : "Return to Review to approve this design."
          : "Approval: " + d.approval.reason;
      },
    };
  }
  const costLine = () =>
    `${usd(info.costs.known_subtotal_cents)} priced so far · ${info.costs.unpriced.length} unpriced`;
  /** @returns {View} */
  function groupView(finding) {
    return {
      title: finding.title,
      render(body) {
        if (finding.requirement) {
          const block = node("section", "", body);
          pair(block, "Requirement", finding.requirement, finding.requirement_text ?? "");
          pair(block, "Evidence", finding.evidence);
        }
        evidenceList(body, "Checks", info.decision.checks.filter((row) => finding.checks.includes(row.id)));
        files(body, finding.sources);
      },
    };
  }
  /** @returns {View} */
  function checksView() {
    return {
      title: "Checks",
      render(body) {
        const brief = node("details", "", body, "brief");
        node("summary", "Original brief", brief);
        node("p", info.intent, brief);
        for (const { title, rows } of checkGroups(info)) evidenceList(body, title, rows);
      },
    };
  }
  /** @returns {View} */
  function costsView() {
    return {
      title: "Costs",
      render(body) {
        const cost = info.costs;
        const block = node("section", "", body);
        if (!cost) return void node("p", "This run has no saved price estimate.", block);
        node("h3", costLine(), block);
        node("p", cost.basis + " Not a total.", block, "quiet");
        const list = node("div", "", block, "rows");
        list.dataset.rows = "costs";
        for (const line of cost.lines) {
          const item = button("", list, () => push(quoteView(line)));
          node("span", line.name, item);
          node("b", usd(line.extended_cents), item);
        }
      },
    };
  }
  /** @returns {View} */
  function quoteView(line) {
    return {
      title: line.name,
      render(body) {
        const block = node("section", "", body);
        pair(block, "Quantity", `${line.quantity} ${line.unit}`);
        pair(block, "Part number", line.part_number ?? "None recorded");
        if (!line.quote) return void node("p", "No quotation recorded. Unpriced lines stay out of the subtotal.", block);
        pair(block, "Unit price", usd(line.quote.unit_cents), "From records");
        pair(block, "Line", usd(line.extended_cents));
        pair(block, "Seller", line.quote.seller, line.quote.date);
        node("p", "Listing: " + line.quote.url, block, "quiet");
        files(body, ["costs.csv", "costs.json"]);
      },
    };
  }
  /** @returns {View} */
  function historyView() {
    return {
      key: "history",
      title: "History",
      render(body) {
        const list = node("div", "", body, "rows");
        list.dataset.rows = "runs";
        for (const row of historyRows(info)) {
          const item = button("", list, () => switchRun(row.id));
          node("span", "Run " + row.id, item);
          node("small", row.note, item);
          if (row.selected) item.setAttribute("aria-current", "true");
        }
      },
    };
  }
  /** @returns {View} */
  function massView() {
    const b = info.balance;
    return {
      title: "Mass inputs",
      render(body) {
        const block = node("section", "", body);
        support(block, b);
        node(
          "p",
          `Top view. The dot marks the estimated centre of mass and the dashed box shows where it could shift. ` +
            `Nominal margin ${b.margin_mm.toFixed(2)} mm. Lower bound ${b.margin_lower_mm.toFixed(2)} mm.`,
          block,
        );
        const list = node("section", "", body);
        node("h3", `Part masses · ${b.total_g} g scenario`, list);
        for (const row of b.parts) massPair(list, named(row.id), row);
        if (b.extras_g) pair(list, "Unmodeled items", b.extras_g + " g", "Estimated");
        node("p", b.model, list, "quiet");
        files(body, ["balance.json"]);
      },
    };
  }
  /** @returns {View} */
  function exportView() {
    return {
      title: info.decision.state === "approved" ? "Files" : "Draft files",
      render(body) {
        if (!busy()) releaseAction(body, info, null, refresh);
        const labels = {
          "assembly.step": "3D model", "costs.csv": "Cost estimate", "connections.csv": "Wiring",
          "quantities.csv": "Parts list", "energy.csv": "Power use", "balance.json": "Balance",
        };
        const list = node("div", "", body, "rows");
        list.dataset.rows = "files";
        const details = node("details", "", body, "brief");
        node("summary", "Technical details", details);
        for (const file of [...info.downloads, "manifest.json"]) {
          const link = node("a", labels[file] || file, labels[file] ? list : details, "file");
          if (labels[file]) node("small", file.split(".").pop().toUpperCase(), link);
          link.href = run + "/" + file;
          link.download = file;
        }
        node("p", "STEP keeps the original part positions. The 3D view centers them for display.", details, "quiet");
      },
    };
  }
  // A run that corrected a failure says so on its result: the check, its value then and now.
  /** @type {{check:string, from:string, before:string}|null} */
  let fixed = null;
  /** @param {{run:string, check:string}} answered */
  async function confirmFix(answered) {
    const now = info.decision.checks.find((r) => r.id === answered.check);
    let before = "";
    try {
      /** @type {{decision:import("./studio.js").Decision}} */
      const earlier = await read(answered.run + "/summary");
      before = earlier.decision.checks.find((r) => r.id === answered.check)?.shown ?? "";
    } catch {
      // The earlier run may be unreadable now. The result still names it.
    }
    if (info !== review.info || !now) return;
    fixed = before ? { check: now.id, from: answered.run, before } : null;
    get("mark").replaceChildren();
    mark(now.status, get("mark"));
    get("finding-title").textContent = `${human(now.id)} ${now.status === "pass" ? "passes" : "changed"}.`;
    get("finding-detail").textContent =
      before && now.shown ? `${before} in run ${answered.run}, now ${now.shown}.` : `It failed in run ${answered.run}.`;
    get("finding").hidden = false;
  }

  return { result, reviewView, historyView, evidenceList };
}

function support(block, balance) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 250 154");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", "Top view of the supports with the estimated centre of mass and its bounds");
  const [min, max] = balance.centre_bounds_mm;
  const points = [...balance.support_mm, min, max];
  const xs = points.map((p) => p[0]),
    ys = points.map((p) => p[1]);
  const scale = Math.min(202 / (Math.max(...xs) - Math.min(...xs)), 106 / (Math.max(...ys) - Math.min(...ys)));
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
  for (const p of balance.support_mm) shape("circle", { cx: x(p[0]), cy: y(p[1]), r: 4, fill: "#397361" });
  shape("rect", {
    x: x(min[0]),
    y: y(max[1]),
    width: (max[0] - min[0]) * scale,
    height: (max[1] - min[1]) * scale,
    fill: "none",
    stroke: "#8a5a00",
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
