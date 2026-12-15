/** @typedef {{key?:string, title:string, render:(body:HTMLElement)=>void}} View */

// One panel owns the navigation stack, including focus and scroll positions.
// Playback can borrow the screen and hand it back without mutating the views.
export function createPanels({ get, canvas, context, onClose }) {
  const body = get("body");
  const document = body.ownerDocument;
  const targets = () => [...body.querySelectorAll("button, a, input, select, summary")];
  const sections = () => [...body.querySelectorAll("details")];
  let opener = null;
  let stack = [];

  function remember() {
    const top = stack.at(-1);
    if (!top) return;
    top.scroll = body.scrollTop;
    top.restore = targets().indexOf(document.activeElement);
    top.expanded = sections().map(section => section.open);
  }

  function draw() {
    const { view, scroll, restore, expanded } = stack.at(-1);
    get("panel").hidden = false;
    document.body.dataset.panel = "open";
    context();
    get("panel-title").textContent = view.title;
    get("back").hidden = stack.length < 2;
    body.replaceChildren();
    view.render(body);
    // A focused check can live inside a collapsed part or evidence section.
    // Restore its container before measuring scroll or focusing the row.
    if (expanded) sections().forEach((section, i) => {
      if (i < expanded.length) section.open = expanded[i];
    });
    body.scrollTop = scroll;
    const target = restore >= 0 ? targets()[restore] : null;
    (target || get("panel-title")).focus({ preventScroll: restore >= 0 });
  }

  /** @param {View} view @param {HTMLElement|null} from */
  function start(view, from) {
    opener = from ?? document.activeElement;
    stack = [];
    push(view);
  }

  /** @param {View} view */
  function push(view) {
    remember();
    stack.push({ view, scroll: 0, restore: -1 });
    draw();
  }

  function back() {
    if (stack.length < 2) return close();
    stack.pop();
    draw();
  }

  function dismiss() {
    stack = [];
    opener = null;
    body.replaceChildren();
    get("panel").hidden = true;
    document.body.dataset.panel = "";
  }

  function close() {
    const target = opener?.isConnected && !opener.closest("[hidden]") ? opener : canvas;
    dismiss();
    onClose();
    target.focus();
  }

  function suspend() {
    remember();
    const saved = { stack, opener };
    dismiss();
    return () => {
      stack = saved.stack;
      opener = saved.opener;
      if (stack.length) draw();
      else canvas.focus();
    };
  }

  get("back").onclick = back;
  get("close").onclick = close;
  return {
    start, push, back, close, dismiss, suspend,
    render() {
      remember();
      draw();
    },
    get opener() { return opener; },
    get open() { return stack.length > 0; },
    get key() { return stack.at(-1)?.view.key; },
  };
}
