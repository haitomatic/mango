import assert from "node:assert/strict";
import test from "node:test";
import { createInspection } from "../src/mango/web/inspection.js";
import { createPanels } from "../src/mango/web/panels.js";

function workspace() {
  const page = { body: { dataset: {} }, activeElement: null };
  const nodes = new Map();
  function element() {
    return {
      ownerDocument: page, hidden: true, scrollTop: 0, isConnected: true,
      controls: [], sections: [],
      querySelectorAll(query) { return query === "details" ? this.sections : this.controls; },
      querySelector() { return null; },
      replaceChildren() { this.controls = []; this.sections = []; },
      setAttribute() {},
      closest() { return null; },
      focus() { page.activeElement = this; },
    };
  }
  function get(id) {
    if (!nodes.has(id)) nodes.set(id, element());
    return nodes.get(id);
  }
  const canvas = get("canvas");
  const panels = createPanels({ get, canvas, context() {}, onClose() {} });
  const view = {
    saves: 0, restores: [], highlights: [],
    save() { return { camera: ++this.saves }; },
    restore(value) { this.restores.push(value); },
    highlight(ids) { this.highlights.push(ids); },
    fit() {}, redraw() {},
  };
  const inspection = createInspection({ get, canvas, view, panels, named: id => id, say() {} });
  const meshes = ["wheel", "motor"].map(id => ({ id, name: id, input: { checked: true } }));
  const views = {
    partsView() { return { title: "Parts", render() {} }; },
    partView(id) {
      return {
        title: id,
        render(body) {
          body.sections = [{ open: false }];
          body.controls = [element(), element()];
        },
      };
    },
  };
  inspection.bind(meshes, views);
  return { page, view, canvas, get, panels, inspection, meshes, views };
}

test("selecting a second isolated part keeps just that mesh and restores the original camera once", () => {
  const { inspection, meshes, view } = workspace();
  inspection.select("motor");
  inspection.isolate(meshes[1]);
  const original = inspection.camera();
  assert.deepEqual(meshes.map(m => m.input.checked), [false, true]);
  inspection.select("wheel", true);
  assert.deepEqual(meshes.map(m => m.input.checked), [true, false]);
  assert.equal(inspection.camera(), original);
  assert.equal(view.saves, 1);
  inspection.showAll();
  inspection.leave();
  assert.deepEqual(view.restores, [original]);
  assert.deepEqual(meshes.map(m => m.input.checked), [true, true]);
  assert.equal(inspection.active, false);
});

test("returning from a failure restores inspection, the open section, scroll and keyboard focus", () => {
  const { inspection, panels, get, page } = workspace();
  inspection.select("wheel");
  const body = get("body");
  body.sections[0].open = true;
  body.controls[1].focus();
  body.scrollTop = 120;
  panels.push({ title: "Evidence", render(body) { body.controls = [get("failure")]; } });
  get("failure").focus();
  const restore = inspection.suspend();
  assert.equal(panels.open, false);
  assert.equal(get("viewbar").hidden, true);
  page.body.dataset.mode = "motion";
  restore();
  assert.equal(page.body.dataset.mode, "inspect");
  assert.equal(get("result").hidden, true);
  assert.equal(get("viewbar").hidden, false);
  assert.equal(page.activeElement, get("failure"));
  inspection.escape();
  assert.equal(body.sections[0].open, true);
  assert.equal(body.scrollTop, 120);
  assert.equal(page.activeElement, body.controls[1]);
  inspection.escape();
  assert.equal(panels.open, false);
  inspection.escape();
  assert.equal(inspection.active, false);
});

test("refresh keeps the selected mesh, switching runs discards it and ignores stale picks", () => {
  const { inspection, meshes, views, panels, view } = workspace();
  inspection.select("wheel");
  inspection.isolate(meshes[0]);
  inspection.bind(meshes, views);
  inspection.refresh();
  assert.equal(inspection.selected, "wheel");
  assert.equal(inspection.isolated, true);
  inspection.clear();
  inspection.bind([meshes[1]], views);
  inspection.select("wheel");
  assert.equal(inspection.selected, null);
  assert.equal(inspection.part("wheel"), undefined);
  assert.equal(panels.open, false);
  assert.equal(view.restores.length, 1);
  assert.deepEqual(view.highlights.at(-1), []);
});
