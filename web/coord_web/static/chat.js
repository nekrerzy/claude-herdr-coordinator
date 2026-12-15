// The coordinator conversation: one chronological, labelled log drawn live from the transcript (SSE), with older
// pages loaded on scroll-up, tool calls as disclosures, and the composer. The list only grows: live items are
// appended, older pages are put on top with the view anchored, nothing is re-rendered on refresh.
"use strict";

import { api, enc, fmtTime, h, icon, shortModel, toast } from "./ui.js";
import { coordLabel } from "./shell.js";
import { confirmDiscard } from "./overlays.js";

function md(text, breaks) {
  const R = window.CoordRender;
  if (!R) return h("p", { class: "pre" }, text);
  try { return R.renderMarkdown(text, { breaks }); } catch (e) { console.warn(e); return h("p", { class: "pre" }, text); }
}

function codeOf(text, lang, label, error) {
  const R = window.CoordRender;
  return R ? R.codeBlock(text, lang, { label, error }) : h("pre", {}, text);
}

function toolBody(rec) {
  const it = rec.item;
  const out = [it.command ? codeOf(it.command, "bash", "bash") : codeOf(it.input || "{}", "json", "input")];
  if (rec.result) {
    const r = rec.result;
    let text = r.text || "", lang = "";
    if (!text) out.push(h("p", { class: "meta" }, r.error ? "Error with no output." : "Empty result."));
    else {
      try { const v = JSON.parse(text); if (v && typeof v === "object") { text = JSON.stringify(v, null, 2); lang = "json"; } } catch (_) { /* plain text */ }
      out.push(codeOf(text, lang, r.error ? "error" : "result", r.error));
    }
  } else out.push(h("p", { class: "meta" }, "No result yet."));
  return out;
}

// hooks: {onDialog(): open the coordinator's dialog, expandLink: node for the heading}
export function chatPanel(name, hooks = {}) {
  const C = window.CoordChat;
  const log = new C.ChatLog();
  const top = h("div", { class: "log-top" });
  const list = h("div", { class: "thread" });
  const logEl = h("div", { class: "log", role: "log", "aria-label": "Conversation", tabindex: "0" }, top, list);
  const pill = h("button", { type: "button", class: "btn newpill", hidden: true });
  const headStatus = h("span", { class: "status" }, "Connecting");
  const byline = h("div", { class: "row byline" });
  const status = h("span", { class: "row", role: "status" }, h("span", { class: "status" }, "Connecting…"));
  const taId = `msg-${name}`;
  const ta = h("textarea", { id: taId, rows: "1", placeholder: "Message the coordinator…" });
  const send = h("button", { type: "button", class: "btn primary" }, "Send");
  const clear = h("button", { type: "button", class: "btn plain clear", hidden: true }, "Discard");
  const hint = h("span", { class: "hint" }, "Enter to send", h("span", {}, "Shift + Enter for a new line"));
  const el = h("section", { class: "panel chat", id: "conversation", tabindex: "-1", "aria-label": "Coordinator conversation" },
    h("header", { class: "heading" }, h("h2", {}, "Coordinator"), headStatus, byline, hooks.expandLink || null),
    h("div", { class: "chat-body" }, logEl, pill),
    h("div", { class: "compose-area" },
      h("form", { class: "composer", onsubmit: (e) => { e.preventDefault(); doSend(); } },
        h("div", { class: "entry" }, h("label", { class: "sr", for: taId }, "Message the coordinator"), ta, clear, send),
        h("div", { class: "row meta apart under" }, status, hint))));
  const tools = new Map(); // tool_use_id -> {item, el, body, result, rendered}
  const tail = { run: null }; // the tool row new tool calls join at the bottom
  let stuck = true, unseen = 0, loadingOlder = false, olderError = null, coordStatus = null, sending = false;

  // ---- building
  function addTool(it, state, target) {
    if (!state.run) { state.run = h("div", { class: "tool-row" }); target.append(state.run); }
    const body = h("div", { class: "tool-body" });
    const details = h("details", { class: "tool" },
      h("summary", { title: it.summary || it.name }, icon("right"), h("span", {}, `${it.name}${it.summary ? " · " + it.summary : ""}`)), body);
    const rec = { item: it, el: details, body, result: null, rendered: false };
    details.addEventListener("toggle", () => {
      if (details.open && !rec.rendered) { body.replaceChildren(...toolBody(rec)); rec.rendered = true; }
    });
    tools.set(it.id, rec);
    state.run.append(details);
    const early = log.claim(it.id);
    if (early) attachResult(rec, early);
  }
  function attachResult(rec, r) {
    if (rec.result) return;
    rec.result = r;
    if (r.error) rec.el.classList.add("err");
    if (rec.rendered) rec.body.replaceChildren(...toolBody(rec)); // update in place
  }
  function render(items, state, target) {
    let shown = 0;
    for (const it of items) {
      if (it.kind === "tool") { addTool(it, state, target); continue; }
      if (it.kind === "result") {
        const rec = tools.get(it.tool_use_id);
        if (log.park(it, !!rec)) attachResult(rec, it);
        continue;
      }
      state.run = null;
      if (it.kind === "user") target.append(h("div", { class: "question" }, h("b", {}, "You"), h("div", { class: "md" }, md(it.text, true))));
      else if (it.kind === "assistant") target.append(h("article", { class: "reply", "aria-label": "Coordinator reply" }, h("div", { class: "md" }, md(it.text, false))));
      else if (it.kind === "event") {
        const t = fmtTime(it.ts);
        target.append(h("div", { class: "event" }, h("span", {}, it.text, t ? ` · ${t}` : "")));
      } else continue;
      shown++;
    }
    return shown;
  }

  // ---- scrolling
  const toBottom = () => { logEl.scrollTop = logEl.scrollHeight; };
  const hidePill = () => { unseen = 0; pill.hidden = true; };
  function updateTop() {
    top.replaceChildren();
    if (loadingOlder) top.append(h("span", { role: "status" }, "Loading older messages…"));
    else if (olderError) top.append(h("span", { class: "error" }, `Older messages: ${olderError}`), h("button", { type: "button", class: "btn text", onclick: () => loadOlder() }, "Retry"));
    else if (log.hasOlder()) top.append(h("button", { type: "button", class: "btn text", onclick: () => loadOlder() }, "Load older messages"));
    else if (log.start === 0) top.append("Beginning of the conversation");
  }
  logEl.addEventListener("scroll", () => {
    stuck = C.atBottom(logEl.scrollTop, logEl.scrollHeight, logEl.clientHeight);
    if (stuck) hidePill();
    if (logEl.scrollTop < 150 && !olderError) loadOlder();
  });
  pill.onclick = () => { stuck = true; toBottom(); hidePill(); logEl.focus(); };
  let ro = null;
  if (window.ResizeObserver) {
    ro = new ResizeObserver(() => { if (stuck) toBottom(); });
    ro.observe(logEl);
    ro.observe(list);
  }

  async function loadOlder() {
    if (loadingOlder || !log.hasOlder()) return;
    loadingOlder = true;
    olderError = null;
    updateTop();
    let ok = false;
    try {
      const d = await api(`/api/project/${enc(name)}/chat/older?session=${enc(log.session)}&before=${log.start}`);
      const frag = document.createDocumentFragment();
      render(log.fresh(d.items), { run: null }, frag);
      const oldTop = logEl.scrollTop, oldHeight = logEl.scrollHeight;
      list.prepend(frag);
      logEl.scrollTop = C.anchoredTop(oldTop, oldHeight, logEl.scrollHeight);
      log.start = d.start;
      ok = true;
    } catch (e) {
      olderError = e.message;
    } finally {
      loadingOlder = false;
      updateTop();
    }
    if (ok && log.hasOlder() && logEl.scrollTop < 150) setTimeout(loadOlder, 50); // still at the top: keep going
  }

  // ---- live stream
  const es = new EventSource(`/api/project/${enc(name)}/chat`);
  es.addEventListener("reset", (e) => {
    const d = JSON.parse(e.data);
    if (d.session_id === log.session) return; // a reconnect: keep the list; ids filter the repeat
    list.replaceChildren(); tools.clear(); tail.run = null;
    log.reset(d.session_id, d.start);
    olderError = null;
    stuck = true; hidePill(); updateTop();
    if (hooks.onReset) hooks.onReset(d.session_id);
  });
  es.addEventListener("items", (e) => {
    const d = JSON.parse(e.data);
    const fresh = log.fresh(d.items);
    if (!fresh.length) return;
    const wasStuck = stuck;
    const shown = render(fresh, tail, list);
    if (wasStuck) toBottom();
    else if (shown) {
      unseen += shown;
      pill.replaceChildren(`${unseen} new message${unseen === 1 ? "" : "s"}`, icon("below"));
      pill.hidden = false;
    }
    if (log.hasOlder() && logEl.scrollHeight <= logEl.clientHeight + 10) loadOlder(); // fill a short view
  });
  es.addEventListener("status", (e) => setStatus(JSON.parse(e.data).status));
  es.onerror = () => {
    status.replaceChildren(h("span", { class: "status" }, "Reconnecting to the transcript…"));
    coordStatus = null; // the draft and the last send restrictions stay as they were
  };

  // ---- composer
  function grow() {
    ta.style.height = "auto";
    const cs = getComputedStyle(ta);
    const max = 8 * parseFloat(cs.lineHeight) + parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom);
    ta.style.height = `${Math.min(ta.scrollHeight, max)}px`;
    ta.style.overflowY = ta.scrollHeight > max ? "auto" : "hidden";
  }
  const syncClear = () => { clear.hidden = !ta.value; };
  ta.addEventListener("input", () => { grow(); syncClear(); });
  clear.onclick = () => confirmDiscard(name, () => { ta.value = ""; grow(); syncClear(); ta.focus(); });

  function setStatus(s) {
    if (s === coordStatus) return;
    coordStatus = s;
    const [label, cls] = coordLabel(s);
    headStatus.className = `status ${cls}`;
    headStatus.textContent = label;
    const dialog = s === "blocked", off = dialog || s === "not running";
    ta.disabled = off;
    send.disabled = off || sending;
    ta.placeholder = dialog ? "The coordinator is at a dialog: answer it first." : s === "not running" ? "Start the coordinator to chat." : "Message the coordinator…";
    hint.hidden = off;
    const st = (text, c) => h("span", { class: `status ${c || ""}` }, text);
    if (s === "working") status.replaceChildren(st("Coordinator working · a message you send now is queued", "live"));
    else if (s === "idle" || s === "done") status.replaceChildren(st("Coordinator idle", "pass"));
    else if (dialog) {
      status.replaceChildren(st("The coordinator is at a dialog", "wait"),
        hooks.onDialog ? h("button", { type: "button", class: "btn text", onclick: hooks.onDialog }, "Answer it") : null);
    } else if (s === "not running") {
      status.replaceChildren(st("Coordinator not running"), h("button", { type: "button", class: "btn", onclick: startCoord }, "Start coordinator"));
    } else if (s === "unknown") status.replaceChildren(st("Herdr unreachable: status unknown"));
    else status.replaceChildren(st(`Coordinator: ${s}`));
  }
  async function startCoord(e) {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "Starting…";
    try { const r = await api(`/api/project/${enc(name)}/start`, {}); toast(r.out || "Coordinator started"); }
    catch (err) { toast(err.message, true); btn.disabled = false; btn.textContent = "Start coordinator"; }
  }
  async function doSend() {
    const text = ta.value.trim();
    if (!text || ta.disabled || sending) return;
    sending = true;
    send.disabled = true;
    try {
      await api(`/api/project/${enc(name)}/send`, { text });
      ta.value = ""; grow(); syncClear();
      stuck = true; toBottom(); hidePill();
      toast("Message sent");
    } catch (e) { toast(`Not sent: ${e.message}`, true); }
    finally { sending = false; send.disabled = ta.disabled; ta.focus(); }
  }
  send.onclick = doSend;
  ta.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); doSend(); } });

  function setMeta(c) {
    const model = c.model ? `${shortModel(c.model)} / ${c.effort || "?"}` : "Model ?";
    const pct = c.context_pct;
    byline.replaceChildren(h("span", { class: "meta" }, model),
      pct !== null && pct !== undefined ? h("span", { class: "usage meta" }, "Context",
        h("span", { class: "meter", "aria-hidden": "true" }, h("span", { style: `width:${Math.max(0, Math.min(100, pct))}%` })),
        h("span", { class: "num" }, `${pct}%`)) : null);
  }

  return {
    el, setStatus, setMeta,
    focusComposer() { el.scrollIntoView({ block: "nearest" }); ta.focus(); },
    close() { es.close(); if (ro) ro.disconnect(); },
    refit() { if (stuck) toBottom(); },
  };
}
