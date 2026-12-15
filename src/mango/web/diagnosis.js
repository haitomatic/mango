import { human } from "./elements.js";

/** @typedef {import("./motion.js").Failure} Failure */
/** @typedef {import("./review.js").Row} Row */

const limit = (n, unit) => n + (unit === "deg" ? "°" : unit === "s" ? " s" : " mm");
/** A value beside its limit, with enough decimals to show which side of it the value lies. @param {Failure} f */
function reading(f) {
  const digits = f.unit === "deg" ? 1 : 3;
  const close = Math.abs(f.observed - f.limit) < 0.5 * 10 ** -digits && f.observed !== f.limit;
  const text = f.observed.toFixed(close ? 6 : digits).replace(/0+$/, "").replace(/\.$/, "");
  return limit(text, f.unit);
}
/** What a check measured at its first failure, in words. @param {Failure} f @param {(id:string)=>string} named */
export function measured(f, named) {
  const who = f.parts.map(named).join(", ");
  const value = reading(f),
    bound = limit(f.limit, f.unit);
  if (f.measure === "path_error") return `${who} is ${value} from the requested path, beyond the ${bound} limit.`;
  if (f.measure === "corner_error")
    return `${who} misses corner ${f.corner}. At its closest it is ${value} away, beyond the ${bound} limit.`;
  if (f.measure === "closure") return `${who} ends ${value} from the last point, beyond the ${bound} limit.`;
  if (f.measure === "rotation_angle") {
    if (f.observed * f.limit < 0) return `${who} is turning the wrong way.`;
    return `${who} turned ${value}. It should have reached ${bound} by now.`;
  }
  if (f.measure === "rotation_duration") return `${who} took ${value} to turn. The requested time was ${bound}.`;
  if (f.measure === "joint_angle") return `${human(f.joint)} reaches ${value}, its limit, moving ${who}.`;
  if (f.measure === "gap" && f.limit === 0) return `${who} touches obstacle ${human(f.obstacle)}.`;
  return `${who} comes within ${value} of obstacle ${human(f.obstacle)}, inside the ${bound} clearance.`;
}

/**
 * One proposed correction for a failure: what the check needs, in words the reviewer can edit.
 * @param {string} check @param {Failure|null} f @param {(id:string)=>string} named @param {Row} [row]
 */
export function proposal(check, f, named, row) {
  if (f) {
    const who = f.parts.map(named).join(", "),
      bound = limit(f.limit, f.unit);
    if (f.measure === "path_error") return `Keep ${who} within ${bound} of the requested path.`;
    if (f.measure === "corner_error") return `Make ${who} pass within ${bound} of corner ${f.corner}.`;
    if (f.measure === "closure") return `Make ${who} finish within ${bound} of the last point.`;
    if (f.measure === "rotation_duration") return `Make ${who} finish the turn in ${bound}.`;
    if (f.measure === "rotation_angle") return f.observed * f.limit < 0
      ? `Reverse the direction of ${who} and keep the requested speed.`
      : `Keep ${who} turning at the requested constant speed.`;
    if (f.measure === "joint_angle") return `Keep ${human(f.joint)} within its ${bound} limit.`;
    return f.limit ? `Keep ${who} at least ${bound} from obstacle ${human(f.obstacle)}.`
      : `Keep ${who} clear of obstacle ${human(f.obstacle)}.`;
  }
  const first = (row?.detail ?? "").split(/(?<=\.) /)[0].replace(/[^.!?]$/, "$&.");
  return `Fix ${human(check).toLowerCase()}.` + (first ? " " + first[0].toUpperCase() + first.slice(1) : "");
}
