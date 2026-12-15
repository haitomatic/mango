import { dimensions } from "./dimensions.js";
import { offerChange } from "./drive.js";
import { button, massPair, node, pair, usd } from "./elements.js";
import { simpleReview } from "./review-views.js";

/** @typedef {import("./panels.js").View} View */
const MOTORS = ["left_motor", "right_motor"];

export function createPartViews({
  review, parts, named, panels, read, switchRun, busy, drive,
  inspection, composer, comparePart, evidenceList,
}) {
  const { info, run, runs, bounds } = review;
  const { render } = panels;
  /** @returns {View} */
  function partsView() {
    return {
      title: `Parts · ${parts.length}`,
      render(body) {
        if (drive.canChangeMotors()) drive.partSearch(body);
        const list = node("div", "", body, "rows");
        list.dataset.rows = "parts";
        for (const m of parts) {
          const row = button("", list, () => inspection.select(m.id, true));
          row.classList.toggle("selected", m.id === inspection.selected);
          node("i", "", row, "swatch").style.backgroundColor = m.color;
          node("span", named(m.id), row);
          if (!m.input.checked) node("small", "Hidden", row);
          else if (composer?.board(m.id)) node("small", "Change driver", row);
        }
        if (parts.some((m) => !m.input.checked)) button("Show all", body, () => (inspection.showAll(), render()), "wide");
      },
    };
  }
  /** @returns {View} */
  function partView(id) {
    const part = inspection.part(id);
    return {
      title: named(id),
      render(body) {
        const canEdit = composer && simpleReview(info) && !busy();
        // A catalog part leads with what each alternative would change, and changes in one step.
        const slot = id === "driver" && drive.canChangeDriver() ? "driver"
          : MOTORS.includes(id) && drive.canChangeMotors() ? "motor" : null;
        const board = canEdit && composer.board(id);
        const offers = slot || board ? node("div", "", body, "swaps") : null;
        const actions = node("div", "", body, "inline");
        if (inspection.isolated) {
          button("Show all", actions, () => {
            inspection.showAll();
            inspection.highlight();
            render();
          }, "primary");
        } else {
          button("Show only this part", actions, () => {
            inspection.isolate(part);
            render();
          }, canEdit || slot ? "" : "primary");
        }
        button(part.input.checked ? "Hide" : "Show", actions, () => {
          inspection.toggle(part);
          render();
        });
        const block = node("section", "", body);
        if (board) {
          const summary = info;
          offerChange(offers, summary, "driver", board.boards,
            number => read("jobs/board/" + encodeURIComponent(id) + "/" + number).catch(() => null),
            number => {
              inspection.leave();
              inspection.showAll();
              composer.swap(id, number, summary.candidate);
            }, switchRun, board.number);
        } else if (slot) {
          drive.offer(offers, slot);
          button("Wiring and details", offers, slot === "driver" ? drive.openDriver : drive.openMotors, "wide");
        } else if ((id === "driver" || MOTORS.includes(id)) && info.drive && drive.available && !busy()) {
          const reviewable = info.decision.actions.find(action => action.id === "reviewable");
          if (reviewable) {
            node("p", "Changes start from the last reviewed version.", block, "quiet");
            button("Open run " + reviewable.run, block, () => switchRun(reviewable.run), "wide");
          }
        }
        const changes = node("div", "", block, "part-actions");
        if (info.candidate && Object.hasOwn(bounds ?? {}, id)) {
          button("Dimensions", changes, () => dimensions(read, run, info.candidate, parts, id, named(id)));
        }
        if (canEdit) {
          button("Change this part", changes, () => {
            inspection.leave();
            inspection.showAll();
            composer.selectPart({ id, name: named(id), base: info.candidate });
          }, board ? "" : "primary");
        }
        if (!info.attempt && runs.some(row => Number(row.id) < Number(run))) {
          button("Compare", changes, () => comparePart(id, run));
        }
        const details = node("details", "", block);
        node("summary", "Technical details", details);
        if (named(id) !== part.name) pair(details, "Name", part.name);
        pair(details, "Part ID", part.id);
        const exact = Object.hasOwn(bounds ?? {}, id);
        const [low, high] = exact ? bounds[id] : [part.low, part.high];
        pair(details, "Size", high.map((v, k) => +(v - low[k]).toFixed(3)).join(" × ") + " mm",
          exact ? "STEP bounds" : "Mesh estimate");
        const mass = info.balance?.parts?.find(row => row.id === id);
        if (mass) massPair(details, "Mass", mass);
        const line = info.costs?.lines.find((row) => row.instances.includes(id));
        if (line?.part_number) pair(details, "Part number", line.part_number, "From records");
        if (line) pair(details, "Unit price", line.quote ? usd(line.quote.unit_cents) : "Unpriced",
          line.quote ? `${line.quote.seller}, ${line.quote.date}` : "");
        const related = info.decision.checks.filter((row) => row.parts.includes(id));
        if (related.length) evidenceList(details, "Checks about this part", related);
      },
    };
  }

  return { partsView, partView };
}
