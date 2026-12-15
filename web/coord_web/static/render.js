// Markdown for the chat and worker documents: marked (GFM) -> DOMPurify -> DOM, plus code blocks with highlight.js.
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

  const SHELL = new Set(["bash", "sh", "shell", "console", "zsh"]);
  const SVG = "http://www.w3.org/2000/svg";
  function copyIcon(doc) {
    const svg = doc.createElementNS(SVG, "svg");
    svg.setAttribute("class", "ico");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    const path = doc.createElementNS(SVG, "path");
    path.setAttribute("d", "M9 8h12v13H9zM5 16H3V3h12v2");
    svg.append(path);
    return svg;
  }

  // Copy the original bytes; on failure select the text so it can be copied by hand.
  function copyButton(doc, text, label, codeEl) {
    const btn = doc.createElement("button");
    btn.type = "button";
    btn.className = "btn plain copy";
    btn.setAttribute("aria-label", `Copy ${label}`);
    const word = doc.createElement("span");
    word.textContent = "Copy";
    btn.append(copyIcon(doc), word);
    btn.addEventListener("click", async () => {
      try {
        await root.navigator.clipboard.writeText(text);
        word.textContent = "Copied";
      } catch (_) {
        word.textContent = "Copy failed";
        try {
          const range = doc.createRange();
          range.selectNodeContents(codeEl);
          const sel = root.getSelection();
          sel.removeAllRanges();
          sel.addRange(range);
        } catch (_) { /* nothing to select */ }
      }
      setTimeout(() => { word.textContent = "Copy"; }, 1500);
    });
    return btn;
  }

  // A code block. One-line shell samples: a prompt marker, the command and Copy at the end. Others: a header with
  // the language (or input / result / error) and Copy, over a locally scrolling <pre>.
  function codeBlock(text, lang, opts = {}) {
    const doc = root.document;
    const label = opts.label || lang || "text";
    const wrap = doc.createElement("div");
    wrap.className = "block";
    wrap.dataset.lang = label;
    const pre = doc.createElement("pre");
    pre.tabIndex = 0;
    const code = doc.createElement("code");
    const lit = highlight(text, lang);
    if (lit) { code.className = "hljs"; code.append(lit); } else code.textContent = text;
    pre.append(code);
    if (!opts.label && SHELL.has((lang || "").toLowerCase()) && !text.includes("\n")) {
      wrap.classList.add("single");
      const prompt = doc.createElement("span");
      prompt.className = "prompt";
      prompt.setAttribute("aria-hidden", "true");
      prompt.textContent = "$";
      wrap.append(prompt, pre, copyButton(doc, text, label, code));
      return wrap;
    }
    const head = doc.createElement("div");
    head.className = "block-head";
    const name = doc.createElement("span");
    name.textContent = label;
    if (opts.error) name.className = "err";
    head.append(name, copyButton(doc, text, label, code));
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
      for (const th of table.querySelectorAll("thead th")) th.setAttribute("scope", "col");
      const box = root.document.createElement("div");
      box.className = "table-wrap";
      box.setAttribute("role", "region");
      box.setAttribute("aria-label", "Table");
      box.tabIndex = 0;
      table.replaceWith(box);
      box.append(table);
    }
    return frag;
  }

  root.CoordRender = { renderMarkdown, codeBlock, highlight };
})(window);
