// Overlays (SPEC "Overlay system"): the grouped inbox, approval / task / todo items from any project, the
// terminal panel, the terminals directory, worker-document and ledger drawers, and the discard confirmation.
// Every one keeps its owning project and pane, so a decision always goes to the right place.
"use strict";

import { api, enc, fmtTime, h, icon, openDialog, toast } from "./ui.js";
import { onOverview, refreshOverview, store } from "./shell.js";

// ---------------------------------------------------------------- the workspace queue
// One record per item across projects, approvals first, then failures, blocked work and todos.
export function queueItems(o) {
  const out = [];
  for (const p of (o && o.projects) || []) {
    const a = p.attention || {};
    for (const d of a.dialogs || []) {
      out.push({ key: `${p.name}|d|${d.pane}`, project: p.name, kind: "dialog", rank: 0, label: d.role === "coordinator" ? "Dialog" : "Approval", cls: "wait", title: d.role === "coordinator" ? "coordinator" : d.task, item: d });
    }
    for (const t of a.failed || []) out.push({ key: `${p.name}|f|${t.task}`, project: p.name, kind: "failed", rank: 1, label: "Failed", cls: "bad", title: t.task, item: t });
    for (const t of a.blocked || []) out.push({ key: `${p.name}|b|${t.task}`, project: p.name, kind: "blocked", rank: 2, label: "Blocked", cls: "wait", title: t.task, item: t });
    for (const t of a.todos || []) out.push({ key: `${p.name}|t|${t.id}`, project: p.name, kind: "todo", rank: 3, label: `Todo #${t.id}`, cls: "", title: t.text, item: t });
  }
  return out.sort((x, y) => x.rank - y.rank); // stable: project order within a rank
}

export function openItem(q) {
  if (q.kind === "dialog") return openApproval(q.project, q.item);
  if (q.kind === "todo") return openTodo(q.project, q.item);
  return openTask(q.project, q.item, q.kind);
}

// ---------------------------------------------------------------- inbox (grouped by project)
export function openInbox() {
  const dlg = openDialog({ title: "Needs you", sub: " ", body: [] });
  const sub = dlg.titleEl.nextSibling;
  const draw = () => {
    const items = queueItems(store.data);
    const projects = [...new Set(items.map((q) => q.project))];
    sub.textContent = items.length ? `${items.length} item${items.length === 1 ? "" : "s"} across ${projects.length} project${projects.length === 1 ? "" : "s"}` : "";
    const kids = [];
    if (!store.data && store.error) kids.push(h("p", { class: "error" }, `Could not load the workspace: ${store.error}`), h("button", { type: "button", class: "btn", onclick: refreshOverview }, "Retry"));
    else if (!store.data) kids.push(h("p", { class: "meta" }, "Loading…"));
    else if (!items.length) kids.push(h("p", {}, "All clear: nothing needs you in any project."));
    else {
      if (store.error) kids.push(h("p", { class: "meta" }, `Last refresh failed (${store.error}); showing the last known items.`));
      for (const p of projects) {
        kids.push(h("section", { class: "inbox-group", "aria-label": p }, h("h3", {}, p),
          items.filter((q) => q.project === p).map((q) => h("button", { type: "button", class: "item", "data-key": q.key, onclick: () => openItem(q) },
            h("span", {}, h("span", { class: q.cls }, q.label), ` · ${q.title}`), icon("right")))));
      }
    }
    const focused = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.key : null;
    dlg.setBody(kids);
    if (focused) { const again = dlg.body.querySelector(`[data-key="${CSS.escape(focused)}"]`); if (again) again.focus(); }
  };
  const off = onOverview(draw);
  dlg.el.addEventListener("close", off);
  draw();
}

// ---------------------------------------------------------------- approval (a pane at a dialog)
// The raw screen with the selection marker, the numbered choices bound to their real option numbers, and the
// keys. Never infers or pre-selects an answer.
export function dialogScreen(pane) {
  const state = { lines: null, options: [], error: null, listeners: new Set(), sent: null };
  state.refresh = async () => {
    try {
      const d = await api(`/api/dialog?pane=${enc(pane)}`);
      state.lines = d.lines || [];
      state.options = d.options || [];
      state.error = null;
    } catch (e) { state.error = e.message; }
    for (const fn of state.listeners) fn(state);
  };
  state.keys = async (k) => {
    try { await api("/api/input", { pane, keys: [k] }); } catch (e) { toast(e.message, true); }
    setTimeout(state.refresh, 400);
  };
  state.answer = async (o, btn) => {
    if (btn) btn.disabled = true;
    try {
      const r = await api("/api/answer", { pane, option: o.n });
      state.sent = o.n;
      toast(`Answered: ${r.label || o.label}`);
    } catch (e) { toast(e.message, true); if (btn) btn.disabled = false; }
    setTimeout(state.refresh, 500);
  };
  return state;
}

export function screenPre(state, last = 14) {
  const pre = h("pre", { class: "screen", tabindex: "0", "aria-label": "Dialog on screen" });
  fillScreen(pre, state, last);
  return pre;
}

// Puts the dialog's screen into `pre` only when its text changed. A first fill scrolls to the selected option; a
// later change keeps the reader's scroll position.
export function fillScreen(pre, state, last = 14) {
  let text;
  if (state.error) text = `Dialog unavailable: ${state.error}`;
  else if (!state.lines) text = "Reading the dialog…";
  else text = state.lines.slice(-last).join("\n") || "(empty screen)";
  if (pre.textContent === text) return false;
  const first = !pre.dataset.filled && !!state.lines;
  const top = pre.scrollTop;
  pre.textContent = text;
  if (state.lines) pre.dataset.filled = "1";
  requestAnimationFrame(() => {
    if (!first) { pre.scrollTop = top; return; }
    const at = state.lines.slice(-last).findIndex((l) => /^\s*[❯>]/.test(l));
    pre.scrollTop = at >= 0 ? Math.max(0, at * 20 - pre.clientHeight / 2) : pre.scrollHeight;
  });
  return true;
}

// One button per option the server recognised, in its order. `compact` (the worker detail) shows the label up to its
// first clause; the full label is in the accessible name, the tooltip and the screen above the buttons.
export function optionButtons(state, compact = false) {
  return state.options.map((o, i) => {
    const full = `${o.n}. ${o.label}`;
    const short = compact ? `${o.n}. ${o.label.split(/,| \(/)[0]}` : `${o.n}. ${o.label.length > 60 ? o.label.slice(0, 57) + "…" : o.label}`;
    return h("button", {
      type: "button", class: `${i === 0 ? "btn primary" : "btn"}${compact ? " option" : ""}`, title: `Answer: ${full}`, "data-option": String(o.n),
      "aria-label": short === full ? null : `Answer ${full}`,
      disabled: state.sent === o.n, onclick: (e) => state.answer(o, e.currentTarget),
    }, short);
  });
}

export function keyButtons(state, pane) {
  const k = (label, key, aria) => h("button", { type: "button", class: "btn", "aria-label": aria || `Send ${label}`, onclick: () => state.keys(key) }, label);
  return h("div", { class: "row keys" },
    h("button", { type: "button", class: "btn", "aria-label": "Send Up", onclick: () => state.keys("up") }, icon("up")),
    h("button", { type: "button", class: "btn", "aria-label": "Send Down", onclick: () => state.keys("down") }, icon("below")),
    k("Enter", "enter"), k("Esc", "esc"),
    h("button", { type: "button", class: "btn text end", onclick: () => openTerminal(pane) }, "Open terminal"));
}

export function openApproval(project, d) {
  const state = dialogScreen(d.pane);
  const coord = d.role === "coordinator";
  const pre = screenPre(state, 200);
  const note = h("p", { class: "meta", hidden: true }, "No numbered choices recognised: use the keys or the terminal.");
  // The body is built once; each poll only changes what changed, so focus and scroll stay where the user left them.
  const dlg = openDialog({
    title: coord ? "Coordinator dialog" : "Approval required",
    body: [h("dl", { class: "kv" }, h("dt", {}, "Project"), h("dd", {}, project), h("dt", {}, "Requested by"),
      h("dd", { class: "mono" }, coord ? "coordinator" : d.task), h("dt", {}, "Pane"), h("dd", { class: "mono" }, d.pane)),
    pre, note, keyButtons(state, d.pane)],
    foot: [],
  });
  dlg.foot.classList.add("options");
  let footSig = null;
  const draw = () => {
    fillScreen(pre, state, 200);
    note.hidden = !(state.lines && !state.options.length && !state.error);
    const sig = JSON.stringify([state.options, state.sent]);
    if (sig === footSig) return;
    footSig = sig;
    const focused = dlg.foot.contains(document.activeElement) ? document.activeElement.dataset.option : null;
    dlg.setFoot(...optionButtons(state), state.sent ? h("span", { class: "feedback", role: "status" }, `Option ${state.sent} sent`) : null);
    if (focused) (dlg.foot.querySelector(`[data-option="${CSS.escape(focused)}"]`) || dlg.el.querySelector(".overlay-head .btn")).focus();
  };
  state.listeners.add(draw);
  draw();
  state.refresh();
  const t = setInterval(state.refresh, 3000);
  dlg.el.addEventListener("close", () => { clearInterval(t); state.listeners.delete(draw); });
}

// ---------------------------------------------------------------- failed / blocked task, todo
export function openTask(project, t, kind) {
  const status = kind === "failed" ? ["Failed", "bad"] : ["Blocked", "wait"];
  const dlg = openDialog({
    title: t.task, sub: project,
    body: [h("span", { class: `status ${status[1]}` }, status[0]), h("p", {}, t.headline || t.title),
      t.headline && t.title ? h("p", { class: "meta" }, t.title) : null],
    foot: [t.pane ? h("button", { type: "button", class: "btn", onclick: () => openTerminal(t.pane) }, "Open terminal") : null,
      h("a", { class: "btn primary", href: `#/p/${enc(project)}/chat`, autofocus: true }, "Tell the coordinator")],
  });
  dlg.el.querySelector("a.btn").addEventListener("click", () => dlg.close());
}

export function openTodo(project, t, onDone) {
  const done = h("button", { type: "button", class: "btn primary" }, "Mark done");
  const copy = t.cmd ? h("button", { type: "button", class: "btn", onclick: () => copyText(t.cmd, "Command copied. Run it yourself, where it says.") }, "Copy command") : null;
  const meta = [t.stream ? `stream ${t.stream}` : null, t.task ? `task ${t.task}` : null].filter(Boolean).join(" · ");
  const dlg = openDialog({
    title: `Todo #${t.id}`, sub: project,
    body: [h("p", {}, t.text), t.cmd ? h("pre", { class: "cmd", tabindex: "0" }, t.cmd) : null,
      t.where ? h("p", { class: "meta" }, `Run it ${t.where === "here" ? "here, on this machine" : `on ${t.where}`}.`) : null,
      meta ? h("p", { class: "meta" }, meta) : null],
    foot: [copy, done],
  });
  done.onclick = async () => {
    done.disabled = true;
    try {
      await api(`/api/project/${enc(project)}/todo-done`, { n: t.id });
      toast(`Todo #${t.id} marked done`);
      dlg.close();
      refreshOverview();
      if (onDone) onDone();
    } catch (e) { toast(e.message, true); done.disabled = false; }
  };
}

export async function copyText(text, ok) {
  try { await navigator.clipboard.writeText(text); toast(ok || "Copied"); }
  catch (_) { toast("Copy failed: select the command and copy it", true); }
}

// ---------------------------------------------------------------- discard draft
export function confirmDiscard(project, onDiscard) {
  const keep = h("button", { type: "button", class: "btn", autofocus: true }, "Keep editing");
  const discard = h("button", { type: "button", class: "btn destructive" }, "Discard draft");
  const dlg = openDialog({
    title: "Discard draft?", role: "alertdialog",
    body: [h("p", {}, "This removes your unsent message to the ", h("b", {}, project), " coordinator. The conversation stays as it is.")],
    foot: [keep, discard],
  });
  keep.onclick = () => dlg.close();
  discard.onclick = () => { onDiscard(); dlg.close(); };
}

// ---------------------------------------------------------------- worker documents and ledgers (drawer)
export function diffNodes(text) {
  const code = h("code");
  for (const line of text.split("\n")) {
    const cls = line.startsWith("+++") || line.startsWith("---") || line.startsWith("diff --git") ? "file"
      : line.startsWith("+") ? "add" : line.startsWith("-") ? "del" : line.startsWith("@@") ? "hunk" : null;
    code.append(h("span", cls ? { class: cls } : {}, line || " "));
  }
  return h("pre", { class: "diff", tabindex: "0", "aria-label": "Diff" }, code);
}

function mdNodes(text) {
  const R = window.CoordRender;
  try { return h("div", { class: "md small" }, R ? R.renderMarkdown(text) : text); } catch (_) { return h("div", { class: "doc-text" }, text); }
}

// docs: [{key: "result"|"review"|"diff", label}] available for the task; pane: its terminal if any
export function openDocs(project, task, docs, which, pane) {
  if (!docs.length) return;
  const base = `/api/project/${enc(project)}/task/${enc(task)}`;
  let current = docs.some((d) => d.key === which) ? which : docs[0].key;
  const name = `doc-${Math.random().toString(36).slice(2, 8)}`;
  const tabs = h("div", { class: "tabs", role: "radiogroup", "aria-label": "Worker documents" },
    docs.map((d) => {
      const input = h("input", { type: "radio", name, value: d.key, checked: d.key === current });
      input.addEventListener("change", () => { if (input.checked) { current = d.key; load(); } });
      return h("label", {}, input, h("span", {}, d.label));
    }),
    pane ? h("button", { type: "button", class: "btn plain end", onclick: () => openTerminal(pane) }, icon("terminal"), "Terminal") : null);
  const dlg = openDialog({ kind: "drawer", title: task, label: `${project} / Workers`, tabs, body: [] });
  let seq = 0;
  async function load() {
    const mine = ++seq;
    const doc = docs.find((d) => d.key === current);
    dlg.setBody(h("p", { class: "meta", role: "status" }, `Loading ${doc.label.toLowerCase()}…`));
    try {
      const text = await api(`${base}/${current}`);
      if (mine !== seq) return;
      if (!String(text).trim()) dlg.setBody(h("p", { class: "meta" }, `No ${doc.label.toLowerCase()} content.`));
      else dlg.setBody(current === "diff" ? diffNodes(String(text)) : mdNodes(String(text)));
    } catch (e) {
      if (mine !== seq) return;
      dlg.setBody(h("p", { class: "error" }, `Could not load the ${doc.label.toLowerCase()}: ${e.message}`), h("button", { type: "button", class: "btn", onclick: load }, "Retry"));
    }
  }
  load();
}

export function openLedger(project, stream) {
  const dlg = openDialog({ kind: "drawer", title: stream, sub: `${project} / Ledger`, body: [h("p", { class: "meta", role: "status" }, "Loading the ledger…")] });
  const load = async () => {
    try {
      const text = await api(`/api/project/${enc(project)}/stream/${enc(stream)}`);
      dlg.setBody(String(text).trim() ? mdNodes(String(text)) : h("p", { class: "meta" }, "The ledger is empty."));
    } catch (e) {
      dlg.setBody(h("p", { class: "error" }, `Could not load the ledger: ${e.message}`), h("button", { type: "button", class: "btn", onclick: load }, "Retry"));
    }
  };
  load();
}

// ---------------------------------------------------------------- terminals
export function terminalRecords(panes, onPick) {
  if (!panes.length) return [h("p", { class: "meta" }, "No coordinator or worker panes in any registry.")];
  return panes.map((p) => h("button", { type: "button", class: "record", "data-pane": p.pane, onclick: () => onPick(p.pane) },
    h("span", {}, h("b", {}, `${p.project} / ${p.role === "coordinator" ? "coordinator" : p.task}`), h("br"), h("span", { class: "meta mono" }, p.pane)),
    h("span", { class: "row meta" }, p.live ? (p.status || "no agent") : "pane gone", icon("right"))));
}

export function openTerminals() {
  const dlg = openDialog({ kind: "modal wide", title: "Terminals", sub: "Coordinator and worker panes", body: [h("p", { class: "meta" }, "Loading panes…")] });
  let alive = true, sig = null;
  // Redraw only when the list changed, then put focus back on the same pane's row and keep the scroll position.
  const load = async () => {
    let next;
    try {
      const { panes } = await api("/api/panes");
      next = [JSON.stringify(panes), () => h("div", {}, terminalRecords(panes, (pane) => openTerminal(pane)))];
    } catch (e) { next = [`error:${e.message}`, () => h("p", { class: "error" }, e.message)]; }
    if (!alive || next[0] === sig) return;
    sig = next[0];
    const focused = dlg.body.contains(document.activeElement) ? document.activeElement.dataset.pane : null;
    const top = [dlg.body.scrollTop, dlg.el.scrollTop]; // the body scrolls, or the dialog on short screens
    dlg.setBody(next[1]());
    [dlg.body.scrollTop, dlg.el.scrollTop] = top;
    if (focused) (dlg.body.querySelector(`[data-pane="${CSS.escape(focused)}"]`) || dlg.el.querySelector(".overlay-head .btn")).focus();
  };
  load();
  const t = setInterval(load, 5000);
  dlg.el.addEventListener("close", () => { alive = false; clearInterval(t); });
}

// The terminal panel: identity, the typing warning, key proxies and the stream mode above an xterm buffer.
// Esc typed in the buffer goes to the pane; Close and Back dismiss the panel.
export function openTerminal(pane, { onClose } = {}) {
  const mode = h("select", { class: "input end", "aria-label": "Stream mode" }, h("option", { value: "observe" }, "observe"), h("option", { value: "poll" }, "poll"));
  const stat = h("span", { class: "meta", role: "status" }, "Connecting…");
  const screen = h("div", { class: "term-screen" });
  let term = null;
  const sendKeys = async (keys) => {
    try { await api("/api/input", { pane, keys }); } catch (e) { toast(e.message, true); }
    if (term) term.focus();
  };
  const key = (label, k, aria) => h("button", { type: "button", class: "btn", "aria-label": aria || null, onclick: () => sendKeys([k]) }, label);
  const back = h("button", { type: "button", class: "btn" }, icon("left"), "Back");
  const controls = h("div", { class: "term-controls row keys" }, back,
    h("span", { class: "status wait" }, "Typing goes to this pane"),
    h("div", { class: "row term-keys" }, key(icon("up"), "up", "Send Up"), key(icon("below"), "down", "Send Down"), key("Enter", "enter"), key("Esc", "esc"), key("Tab", "tab"), key("Ctrl-C", "ctrl+c")),
    mode, stat);
  let es = null, onResize = null;
  const dlg = openDialog({
    kind: "console", title: pane, sub: { text: pane, mono: true }, tabs: controls, body: [], closeLabel: "Close terminal",
    onClose: () => { if (es) es.close(); if (onResize) window.removeEventListener("resize", onResize); if (term) term.dispose(); if (onClose) onClose(); },
  });
  dlg.body.replaceWith(screen);
  back.onclick = () => dlg.close();
  dlg.el.addEventListener("cancel", (e) => { if (screen.contains(document.activeElement)) e.preventDefault(); });
  if (!window.Terminal || !window.FitAddon) { screen.textContent = "The terminal library did not load."; return; }
  const css = getComputedStyle(document.documentElement);
  term = new window.Terminal({
    scrollback: 3000, fontSize: 15, fontFamily: "'JetBrains Mono', ui-monospace, monospace", cursorBlink: true,
    theme: { background: css.getPropertyValue("--term").trim() || "#141e2a", foreground: "#edf1f5" },
  });
  const fit = new window.FitAddon.FitAddon();
  term.loadAddon(fit);
  term.open(screen);
  try { fit.fit(); } catch (_) { /* not laid out yet */ }
  onResize = () => { try { fit.fit(); } catch (_) { /* closing */ } };
  window.addEventListener("resize", onResize);
  function connect() {
    if (es) es.close();
    term.reset();
    stat.textContent = "Connecting…";
    es = new EventSource(`/api/term?pane=${enc(pane)}&mode=${mode.value}&cols=${term.cols}&rows=${term.rows}`);
    es.addEventListener("hello", (e) => {
      const d = JSON.parse(e.data);
      dlg.titleEl.textContent = `${d.project} / ${d.role === "coordinator" ? "coordinator" : d.task}`;
    });
    es.addEventListener("mode", (e) => {
      const d = JSON.parse(e.data);
      stat.textContent = (d.mode === "observe" ? "Observing" : "Polling") + (d.reason ? ` (${d.reason})` : "");
    });
    es.addEventListener("frame", (e) => { term.write("\x1b[H\x1b[2J" + JSON.parse(e.data).text.replace(/\r?\n/g, "\r\n")); });
    es.addEventListener("bytes", (e) => { term.write(Uint8Array.from(atob(JSON.parse(e.data).b64), (c) => c.charCodeAt(0))); });
    es.addEventListener("end", (e) => { stat.textContent = `Stream ended: ${JSON.parse(e.data).reason}`; es.close(); });
    es.onerror = () => { stat.textContent = "Stream error: the pane closed, or it is not allowed"; };
  }
  mode.onchange = connect;
  connect();
  let pending = "", timer = null;
  const flush = async () => {
    const data = pending; pending = ""; timer = null;
    if (!data) return;
    try { await api("/api/input", { pane, data }); } catch (e) { toast(e.message, true); }
  };
  term.onData((d) => { pending += d; if (!timer) timer = setTimeout(flush, 15); });
  term.focus();
}

export function eventTime(ts) { return fmtTime(ts); }
