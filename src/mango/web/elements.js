// Text from a project always enters the page as text, including names and evidence.
export const get = id => document.getElementById(id);

export function node(tag, text, parent, css = "") {
  const element = document.createElement(tag);
  element.textContent = text;
  if (css) element.className = css;
  parent.append(element);
  return element;
}
export function button(text, parent, action, css = "") {
  const element = /** @type {HTMLButtonElement} */ (node("button", text, parent, css));
  element.onclick = action;
  return element;
}
export function pair(parent, title, value, note = "") {
  const line = node("div", "", parent, "pair");
  node("span", title, line);
  const b = node("b", value, line);
  if (note) node("small", note, b);
  return line;
}
export const usd = (cents) => (cents == null ? "Unpriced" : "$" + (cents / 100).toFixed(2));
export const human = (key) => key.charAt(0).toUpperCase() + key.slice(1).replaceAll("_", " ");
const MARKS = { fail: ["×", "Failed"], manual: ["◇", "Open"], pass: ["✓", "Passed"], state: ["!", "Attention"] };
export function mark(status, parent) {
  const [symbol, word] = MARKS[status] ?? ["·", status];
  const tag = node("span", "", parent, "mark " + status);
  node("i", symbol, tag).setAttribute("aria-hidden", "true");
  node("span", word, tag);
  return tag;
}

export function massPair(parent, title, row) {
  const note = row.mass_g == null ? "Missing" : row.source === "estimated" ? "Estimated" : "From records";
  pair(parent, title, row.mass_g == null ? "Unknown" : row.mass_g + " g", note);
}
