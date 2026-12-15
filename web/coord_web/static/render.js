// Markdown for chat bubbles: marked (GFM) -> DOMPurify -> DOM, plus code blocks with highlight.js.
// Transcript text is untrusted (tool output, other people's text). Every render is sanitised with an allowlist;
// raw HTML in the Markdown is shown as text, links open in a new tab without opener or referrer, only http(s) and
// mailto links keep their href, and images become links (no remote loads). Exposes window.CoordRender.
"use strict";
(function (root) {
  const ALLOWED_TAGS = [
    "p", "br", "hr", "strong", "b", "em", "i", "del", "s", "code", "pre", "a", "blockquote",
    "ul", "ol", "li", "input", "h1", "h2", "h3", "h4", "h5", "h6",
    "table", "thead", "tbody", "tr", "th", "td", "span",
  ];
  const ALLOWED_ATTR = ["href", "title", "class", "type", "checked", "disabled", "align", "start"];
  const SAFE_HREF = /^(?:https?:|mailto:)/i; // links keep only absolute http(s) and mailto targets
  // DOMPurify checks every allowed attribute's value with this (type="checkbox" too): schemes other than
  // http(s)/mailto are refused; values without a scheme pass here and hrefs are narrowed in the hook below.
  const URI_REGEXP = /^(?:(?:https?|mailto):|[^a-z]|[a-z+.-]+(?:[^a-z+.\-:]|$))/i;
  const PURIFY = {
    ALLOWED_TAGS, ALLOWED_ATTR, ALLOWED_URI_REGEXP: URI_REGEXP, ALLOW_DATA_ATTR: false, ALLOW_ARIA_ATTR: false,
    RETURN_DOM_FRAGMENT: true,
  };
  const CODE_PURIFY = { ALLOWED_TAGS: ["span"], ALLOWED_ATTR: ["class"], RETURN_DOM_FRAGMENT: true };

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

  let hooked = false;
  function hook() {
    if (hooked) return;
    hooked = true;
    root.DOMPurify.addHook("afterSanitizeAttributes", (node) => {
      if (node.tagName === "A") {
        if (node.hasAttribute("href") && !SAFE_HREF.test(node.getAttribute("href").trim())) node.removeAttribute("href");
        if (node.hasAttribute("href")) {
          node.setAttribute("target", "_blank");
          node.setAttribute("rel", "noopener noreferrer");
        }
      } else if (node.tagName === "INPUT") {
        if ((node.getAttribute("type") || "").toLowerCase() !== "checkbox") node.remove();
        else node.setAttribute("disabled", "");
      }
    });
  }

  const parsers = {};
  function parser(breaks) {
    const key = breaks ? "b" : "n";
    if (parsers[key]) return parsers[key];
    const md = new root.marked.Marked({ gfm: true, breaks, async: false });
    md.use({
      renderer: {
        html: (tok) => esc(tok.text), // raw HTML is shown, never interpreted
        image: (tok) => `<a href="${esc(tok.href)}">${esc(tok.text || tok.href)}</a>`,
      },
    });
    return (parsers[key] = md);
  }

  function highlight(text, lang) {
    const hl = root.hljs;
    const name = (lang || "").toLowerCase();
    if (!hl || !name || !hl.getLanguage(name)) return null;
    try {
      return root.DOMPurify.sanitize(hl.highlight(text, { language: name, ignoreIllegals: true }).value, CODE_PURIFY);
    } catch (_) {
      return null;
    }
  }

  // A code block: header (language label, copy button) over a horizontally scrolling <pre>.
  function codeBlock(text, lang, opts = {}) {
    const doc = root.document;
    const wrap = doc.createElement("div");
    wrap.className = "codeblock";
    const head = doc.createElement("div");
    head.className = "codeblock-head";
    const label = doc.createElement("span");
    label.textContent = opts.label || lang || "text";
    const copy = doc.createElement("button");
    copy.type = "button";
    copy.className = "codeblock-copy";
    copy.textContent = "Copy";
    copy.addEventListener("click", async () => {
      try { await root.navigator.clipboard.writeText(text); copy.textContent = "Copied"; }
      catch (_) { copy.textContent = "Copy failed"; }
      setTimeout(() => { copy.textContent = "Copy"; }, 1500);
    });
    head.append(label, copy);
    const pre = doc.createElement("pre");
    const code = doc.createElement("code");
    const lit = highlight(text, lang);
    if (lit) { code.className = "hljs"; code.append(lit); } else code.textContent = text;
    pre.append(code);
    wrap.append(head, pre);
    return wrap;
  }

  // Markdown -> sanitised DocumentFragment, with code blocks and tables made scrollable.
  function renderMarkdown(text, opts = {}) {
    hook();
    const html = parser(!!opts.breaks).parse(String(text ?? ""));
    const frag = root.DOMPurify.sanitize(html, PURIFY);
    for (const pre of [...frag.querySelectorAll("pre")]) {
      const code = pre.querySelector("code");
      const lang = ((code && code.className) || "").match(/language-([\w+#.-]+)/);
      pre.replaceWith(codeBlock((code || pre).textContent.replace(/\n$/, ""), lang ? lang[1] : ""));
    }
    for (const table of [...frag.querySelectorAll("table")]) {
      const box = root.document.createElement("div");
      box.className = "table-wrap";
      table.replaceWith(box);
      box.append(table);
    }
    return frag;
  }

  root.CoordRender = { renderMarkdown, codeBlock, highlight };
})(window);
