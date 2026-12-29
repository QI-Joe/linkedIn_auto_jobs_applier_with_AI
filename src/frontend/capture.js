// 仅修改副本。保留相对层级以便回查控件，不读取文本框内容或凭据。
const output = [];
function collect(root, scope) {
  const copy = root.cloneNode(true);
  const source = root.querySelectorAll("*");
  const dest = copy.querySelectorAll("*");
  for (let i = 0; i < source.length; i++) {
    const el = source[i], node = dest[i];
    if (el.matches("script:not([type='application/ld+json']),style,textarea,[contenteditable=true]")) {
      node.textContent = "";
    }
    if (el.matches("input:not([type=button],[type=submit],[type=reset]),option")) node.removeAttribute("value");
    if (el.matches("input:checked")) node.setAttribute("checked", "");
    else if (el.matches("input")) node.removeAttribute("checked");
    if (el.matches("option")) node.toggleAttribute("selected", el.selected);
    if (el.matches("iframe")) node.removeAttribute("srcdoc");
    if (el.onclick || (getComputedStyle(el).cursor === "pointer" &&
        getComputedStyle(el.parentElement || el).cursor !== "pointer")) node.dataset.probeClick = "true";
    if (el.matches("a,button,input,select,textarea,iframe,[role],[tabindex],[onclick],dialog") ||
        node.dataset.probeClick) {
      if (!el.getClientRects().length || getComputedStyle(el).visibility === "hidden")
        node.dataset.probeHidden = "true";
    }
    if (el.shadowRoot) {
      const box = document.createElement("div");
      box.append(...Array.from(el.shadowRoot.childNodes, part => part.cloneNode(true)));
      output.push({scope:scope + "/shadow[" + i + "]", html:box.outerHTML});
    }
  }
  output.unshift({scope, html:copy.outerHTML});
}
collect(document.documentElement, "document");
return {url:location.href, documents:output};
