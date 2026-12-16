/** @typedef {{id:string, mass_g:number|null, source:string}} PartMass */
/** @typedef {{parts:PartMass[], status:string, missing:string[], centre_mm:number[], centre_bounds_mm:number[][],
 * support_mm:number[][], margin_mm:number, margin_lower_mm:number, inertia_kg_m2:number, total_g:number,
 * sourced_g:number, extras_g:number, model:string}} Balance */
/** @typedef {{name:string,instances:string[],part_number:string|null,quantity:number,unit:string,
 * quote:{unit_cents:number,seller:string,date:string,url:string}|null,extended_cents:number|null}} Cost */
/** @typedef {{id:string,status:string,detail:string,requirement:string|null,requirement_text:string|null,
 * shown:string|null,evidence:string,sources:string[],topic:string,parts:string[],at_s?:number|null}} Row */
/** @typedef {{title:string,detail:string,status:string,tier:number,requirement?:string|null,
 * requirement_text?:string|null,checks:string[],parts:string[],evidence?:string,sources:string[],action:string,
 * at_s?:number|null}} Finding */
/** @typedef {{state:string,revision:string,headline:string,finding:Finding|null,facts:Row[],
 * actions:{id:string,label:string,run?:string}[],approval:{allowed:boolean,reason:string},counts:Record<string,number>,
 * findings:Finding[],checks:Row[],candidate:string,run:string}} Decision */
/** @typedef {{id:string,candidate:string,approved:boolean,current:boolean}} Run */
/** @typedef {{candidate:string,history:Run[],intent:string,assumptions?:string[],downloads:string[],requirements:{id:string,text:string}[],
 * measurements?:{line:string,turn:number,sha256:string}[],
 * verification?:{result:string,plant?:string,firmware?:string},
 * drive?:{number:string,nets:number,counts:number,forward:number,quantity:number,driver?:string,pins?:string[][]},
 * decision:Decision,balance?:Balance,costs?:{lines:Cost[],known_subtotal_cents:number|null,basis:string,unpriced:string[]},
 * energy?:{duration_s:number,peak_rpm:number,energy_wh:number[]|null,repeat_runtime_h:number[]|null,auxiliary_a:number|null},
 * motion?:boolean,attempt?:string|null,attempts?:{id:string,attempt:string}[],geometry?:boolean,name?:string|null}} Summary */

// Only a reviewable result can use the short summary and offer part changes.
/** @param {Summary} info */
export function simpleReview(info) {
  return ["ready", "approved"].includes(info.decision.state) && !info.decision.counts.fail;
}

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
