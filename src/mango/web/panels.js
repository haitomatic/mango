/** @typedef {{key?:string, title:string, render:(body:HTMLElement)=>void}} View */

// One panel owns the navigation stack, including focus and scroll positions.
// Playback can borrow the screen and hand it back without mutating the views.
export function createPanels({ get, canvas, context, onClose }) {
  const body = get("body");
  const targets = () => [...body.querySelectorAll("button, a, input")];
  let opener = null;
  let stack = [];

  function remember() {
    const top = stack.at(-1);
    if (!top) return;
    top.scroll = body.scrollTop;
    top.restore = targets().indexOf(document.activeElement);
  }

  function render(scroll = 0, restore = -1) {
    const { view } = stack.at(-1);
    get("panel").hidden = false;
    document.body.dataset.panel = "open";
    context();
    get("panel-title").textContent = view.title;
    get("back").hidden = stack.length < 2;
    body.replaceChildren();
    view.render(body);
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
    render();
  }

  function back() {
    if (stack.length < 2) return close();
    stack.pop();
    const top = stack.at(-1);
    render(top.scroll, top.restore);
  }

  function dismiss() {
    stack = [];
    opener = null;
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
      const top = stack.at(-1);
      if (top) render(top.scroll, top.restore);
      else canvas.focus();
    };
  }

  get("back").onclick = back;
  get("close").onclick = close;
  return {
    start, push, render, back, close, dismiss, suspend,
    get opener() { return opener; },
    get open() { return stack.length > 0; },
    get key() { return stack.at(-1)?.view.key; },
  };
}
