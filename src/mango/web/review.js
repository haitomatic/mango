// A run is visible only after its summary and any required geometry have both arrived.
// Keep the requested ID separately so a failed read can retry the same version.
export function createReview(read) {
  let requested = "";
  let current = null;
  let generation = 0;

  async function open(id = requested) {
    const ticket = ++generation;
    requested = id;
    current = null;
    try {
      const info = await read((id || "latest") + "/summary");
      if (ticket !== generation) return;
      const run = info.decision.run;
      if (!run || (id && run !== id)) throw new Error("The selected version changed. Reopen it.");
      // A failure before CAD has no geometry. Its diagnostic is still a complete review.
      const model = info.geometry === false ? null : await read(run + "/model");
      if (ticket !== generation) return;
      requested = run;
      current = {
        info,
        bounds: model?.part_bounds_mm ?? null,
        origin: Array.isArray(model?.origin_mm) ? model.origin_mm : null,
      };
      // The viewport owns the large mesh arrays after this handoff.
      return { info, model };
    } catch (error) {
      if (ticket === generation) throw error;
    }
  }

  // An approval or new history row can change the summary without changing the mesh.
  // Keep object identity on a no-op so work in flight still belongs to the open review.
  async function refresh() {
    if (!current) return;
    const ticket = ++generation;
    try {
      const info = await read(requested + "/summary");
      if (ticket !== generation) return;
      const prior = current.info;
      if (info.decision.run !== requested || info.candidate !== prior.candidate ||
          info.attempt !== prior.attempt || info.geometry !== prior.geometry) return "reload";
      if (JSON.stringify(info) === JSON.stringify(prior)) return "same";
      current = { ...current, info };
      return "changed";
    } catch (error) {
      if (ticket === generation) {
        current = null;
        throw error;
      }
    }
  }

  return {
    open,
    refresh,
    get info() { return current?.info ?? null; },
    get run() { return requested; },
    get runs() { return current?.info.history ?? []; },
    get bounds() { return current?.bounds ?? null; },
    get origin() { return current?.origin ?? null; },
  };
}
