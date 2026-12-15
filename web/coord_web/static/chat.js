// The coordinator conversation: one chronological log of turns drawn live from the transcript (SSE). Each turn has a
// header (You / Coordinator / You ran, and the time); consecutive items of one speaker share it. Older pages load on
// scroll-up, tool calls are disclosures inside the coordinator's turn, `!` commands show their output collapsed. The list only grows: live items are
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
  const tail = { turn: null, run: null, shell: null }; // the bottom of the list, where live items join
  let stuck = true, unseen = 0, loadingOlder = false, olderError = null, coordStatus = null, sending = false;

  // ---- building
  const WHO = { you: "You", coordinator: "Coordinator", ran: "You ran" };
  function turnEl(speaker, ts) {
    const t = fmtTime(ts);
    const body = h("div", { class: "turn-body" });
    const el = h("section", { class: `turn ${speaker}`, "data-speaker": speaker, "aria-label": WHO[speaker] },
      h("header", { class: "turn-head" }, h("b", {}, WHO[speaker]), t ? h("time", { datetime: ts }, t) : null), body);
    return { el, body, speaker };
  }
  function addTool(it, state) {
    if (!state.run) { state.run = h("div", { class: "tool-row" }); state.turn.body.append(state.run); }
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
  // A `!` command: the command as a code line; its output (stdout, stderr) collapsed beneath, first lines only.
  function addShell(it, state) {
    const box = h("div", { class: "shell" }, h("pre", { class: "cmd" }, h("span", { class: "prompt", "aria-hidden": "true" }, "$ "), it.command));
    state.turn.body.append(box);
    state.shell = box;
  }
  function outBlock(label, text, cls) {
    const c = C.clipLines(text);
    const pre = h("pre", { class: `out ${cls}`, tabindex: "0" }, c.text);
    const kids = [pre];
    if (c.more) {
      const all = h("button", { type: "button", class: "btn text" }, `Show all ${c.total} lines`);
      all.onclick = () => { pre.textContent = text; all.remove(); };
      kids.push(all);
    }
    return h("details", { class: `tool shell-out ${cls}` },
      h("summary", {}, icon("right"), h("span", {}, `${label} · ${c.total} line${c.total === 1 ? "" : "s"}`)), h("div", { class: "tool-body" }, kids));
  }
  function addShellOutput(it, state) {
    const box = state.shell;
    if (!box) return; // its command is on a page not loaded
    state.shell = null;
    if (!it.stdout && !it.stderr) { box.append(h("p", { class: "meta" }, "No output.")); return; }
    if (it.stdout) box.append(outBlock("Output", it.stdout, ""));
    if (it.stderr) box.append(outBlock("Errors", it.stderr, "err"));
  }
  // state: {turn, run, shell} of the bottom of `target`. Returns how many visible items were added.
  function render(items, state, target) {
    let shown = 0;
    for (const seg of C.groupTurns(items, state.turn ? state.turn.speaker : null)) {
      if (seg.speaker === "event") {
        const it = seg.items[0], t = fmtTime(it.ts);
        target.append(h("div", { class: "event" }, h("span", {}, it.text, t ? ` · ${t}` : "")));
        state.turn = null; state.run = null; state.shell = null;
        shown++;
        continue;
      }
      if (!seg.continues || !state.turn) {
        if (!seg.speaker) { // attachments with no turn on screen
          for (const it of seg.items) if (it.kind === "result") { const rec = tools.get(it.tool_use_id); if (log.park(it, !!rec)) attachResult(rec, it); }
          continue;
        }
        state.turn = turnEl(seg.speaker, seg.ts);
        state.run = null; state.shell = null;
        target.append(state.turn.el);
      }
      for (const it of seg.items) {
        if (it.kind === "tool") { addTool(it, state); continue; }
        if (it.kind === "result") {
          const rec = tools.get(it.tool_use_id);
          if (log.park(it, !!rec)) attachResult(rec, it);
          continue;
        }
        if (it.kind === "shell_output") { addShellOutput(it, state); continue; }
        state.run = null;
        if (it.kind === "user") state.turn.body.append(h("div", { class: "md" }, md(it.text, true)));
        else if (it.kind === "assistant") state.turn.body.append(h("div", { class: "md" }, md(it.text, false)));
        else if (it.kind === "shell") addShell(it, state);
        else continue;
        shown++;
      }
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
    if (wantsOlder()) loadOlder();
  });
  pill.onclick = () => { stuck = true; toBottom(); hidePill(); logEl.focus(); };
  let ro = null;
  if (window.ResizeObserver) {
    ro = new ResizeObserver(() => { if (stuck) toBottom(); });
    ro.observe(logEl);
    ro.observe(list);
  }

  const wantsOlder = () => C.autoLoadOlder({
    connected: el.isConnected, clientHeight: logEl.clientHeight, scrollTop: logEl.scrollTop, scrollHeight: logEl.scrollHeight,
    hasOlder: log.hasOlder(), busy: loadingOlder, failed: !!olderError,
  });
  async function loadOlder() {
    if (loadingOlder || !log.hasOlder()) return;
    loadingOlder = true;
    olderError = null;
    updateTop();
    let ok = false;
    try {
      const d = await api(`/api/project/${enc(name)}/chat/older?session=${enc(log.session)}&before=${log.start}`);
      const frag = document.createDocumentFragment();
      const page = { turn: null, run: null, shell: null };
      render(log.fresh(d.items), page, frag);
      // the page's last turn and the first on screen by the same speaker become one turn
      const first = list.firstElementChild;
      if (page.turn && frag.lastElementChild === page.turn.el && first && first.dataset.speaker === page.turn.speaker) {
        page.turn.body.append(...first.querySelector(".turn-body").childNodes);
        first.remove();
        if (tail.turn && tail.turn.el === first) tail.turn = page.turn;
      }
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
    if (ok && wantsOlder()) setTimeout(() => { if (wantsOlder()) loadOlder(); }, 50); // still at the top: keep going
  }

  // ---- live stream
  const es = new EventSource(`/api/project/${enc(name)}/chat`);
  es.addEventListener("reset", (e) => {
    const d = JSON.parse(e.data);
    if (d.session_id === log.session) return; // a reconnect: keep the list; ids filter the repeat
    list.replaceChildren(); tools.clear(); tail.turn = null; tail.run = null; tail.shell = null;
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
    if (wantsOlder()) loadOlder(); // fill a short view (only while on screen)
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
    refit() { if (stuck) toBottom(); if (wantsOlder()) loadOlder(); },
  };
}
