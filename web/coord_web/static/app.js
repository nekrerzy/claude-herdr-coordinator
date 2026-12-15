// coord web UI. Plain JS, no build step. Everything from the server is data: it is put into the page with
// textContent / DOM nodes only, never innerHTML. Auth rides on the HttpOnly session cookie.
"use strict";

const $ = (id) => document.getElementById(id);
const app = $("app");

// ------------------------------------------------------------------ helpers
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "value") el.value = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid instanceof Node ? kid : String(kid));
  }
  return el;
}

async function api(path, body) {
  const opts = body === undefined ? {} : {
    method: "POST", body: JSON.stringify(body),
    headers: { "Content-Type": "application/json", "X-Coord-Web": "1" },
  };
  const r = await fetch(path, opts);
  const ctype = r.headers.get("Content-Type") || "";
  const data = ctype.startsWith("application/json") ? await r.json().catch(() => ({})) : await r.text();
  if (!r.ok) throw new Error((data && data.error) || `${r.status} ${r.statusText}`);
  return data;
}

let toastTimer = null;
function toast(msg, err) {
  const t = $("toast");
  t.textContent = msg;
  t.className = "toast" + (err ? " err" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.add("hidden"), err ? 8000 : 3500);
}

function showText(title, text, diff) {
  $("modal-title").textContent = title;
  const body = $("modal-body");
  body.replaceChildren();
  if (diff) {
    for (const line of text.split("\n")) {
      const cls = line.startsWith("+") && !line.startsWith("+++") ? "add"
        : line.startsWith("-") && !line.startsWith("---") ? "del" : line.startsWith("@@") ? "hunk" : null;
      body.append(cls ? h("span", { class: cls }, line) : line, "\n");
    }
  } else {
    body.textContent = text;
  }
  $("modal").classList.remove("hidden");
}
$("modal-close").onclick = () => $("modal").classList.add("hidden");
$("modal").addEventListener("click", (e) => { if (e.target === $("modal")) $("modal").classList.add("hidden"); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") $("modal").classList.add("hidden"); });

async function openText(title, path, diff) {
  try { showText(title, await api(path), diff); } catch (e) { toast(e.message, true); }
}

function fmtDuration(s) {
  if (s === null || s === undefined) return null;
  const m = Math.floor(s / 60), hh = Math.floor(m / 60);
  return hh ? `${hh}h ${m % 60}m` : `${m}m`;
}
const shortModel = (m) => (m || "").replace(/^claude-/, "").replace(/-(\d+)-(\d+)/, " $1.$2").replace(/^./, (c) => c.toUpperCase());
const enc = encodeURIComponent;

// Current project: what "Repos" and "New project" act from.
const current = {
  get: () => sessionStorage.getItem("coord.project"),
  set: (p) => sessionStorage.setItem("coord.project", p),
};

// ------------------------------------------------------------------ routing
let cleanup = [];
function onLeave(fn) { cleanup.push(fn); }
function route() {
  for (const fn of cleanup.splice(0)) { try { fn(); } catch (_) { /* closing */ } }
  const parts = location.hash.replace(/^#\/?/, "").split("/").map(decodeURIComponent);
  if (parts[0] === "new") return pageNew();
  if (parts[0] === "repos") return pageRepos();
  if (parts[0] === "terminals") return pageTerminals();
  if (parts[0] === "term" && parts[1]) return pageTerm(parts.slice(1).join("/"));
  if (parts[0] === "p" && parts[1]) return pageProject(parts[1]);
  return pageHome();
}
window.addEventListener("hashchange", route);

function every(ms, fn) {
  let stop = false, t = null;
  const tick = async () => { if (stop) return; try { await fn(); } catch (e) { console.warn(e); } if (!stop) t = setTimeout(tick, ms); };
  tick();
  onLeave(() => { stop = true; clearTimeout(t); });
}

function setCrumb(text) { $("crumb").textContent = text ? `/ ${text}` : ""; }

// ----------------------------------------------------------------- sidebar
let overview = null;
async function loadOverview() {
  overview = await api("/api/overview");
  const hd = $("herdr");
  hd.textContent = overview.herdr.ok ? "Herdr connected" : "Herdr not reachable";
  hd.title = overview.herdr.error || "";
  return overview;
}

function sidebar(selected) {
  const nav = h("nav", { class: "side", "aria-label": "Projects" }, h("div", { class: "side-title" }, "PROJECTS"));
  const list = h("div", { class: "col" });
  const draw = () => {
    list.replaceChildren();
    for (const p of (overview && overview.projects) || []) {
      const idle = p.coordinator === "not running";
      list.append(h("a", { class: "proj" + (p.name === selected ? " sel" : "") + (idle ? " idle" : ""), href: `#/p/${enc(p.name)}` },
        idle ? `${p.name} · idle` : p.name, h("span", { class: "grow" }),
        p.needs ? h("span", { class: "badge", title: "needs you" }, p.needs) : p.ready ? h("span", { class: "ready" }, `${p.ready} ready`) : null));
    }
  };
  nav.append(list, h("a", { class: "newproj", href: "#/new" }, "+ New project"));
  every(5000, async () => { await loadOverview(); draw(); });
  return nav;
}

async function pageHome() {
  setCrumb("");
  const o = await loadOverview().catch((e) => { app.replaceChildren(h("div", { class: "page" }, h("div", { class: "error" }, e.message))); });
  if (!o) return;
  const pick = current.get() && o.projects.find((p) => p.name === current.get()) ? current.get()
    : (o.projects.find((p) => p.needs) || o.projects[0] || {}).name;
  if (pick) location.replace(`#/p/${enc(pick)}`);
  else location.replace("#/new");
}

// ------------------------------------------------------------ project view
function pageProject(name) {
  current.set(name);
  setCrumb("");
  const title = h("h1", {}, name);
  const desc = h("div", { class: "small muted" });
  const coordInfo = h("div", { class: "pill-info" }, "Coordinator");
  const chat = chatPanel(name);
  const needsBox = h("section", { class: "card", "aria-label": "Needs you" });
  const workersBox = h("section", { class: "card", "aria-label": "Workers" });
  const ledgerBox = h("section", { class: "card", "aria-label": "Ledger" });
  const main = h("main", { class: "main" }, h("div", { class: "head" }, title, desc, h("span", { class: "grow" }), coordInfo), chat.el);
  const aside = h("aside", { class: "aside", "aria-label": "Needs you and workers" }, needsBox, workersBox, ledgerBox);
  app.replaceChildren(h("div", { class: "layout" }, sidebar(name), main, aside));

  const dialogs = new Map(); // pane -> rendered dialog card (kept across refreshes so buttons do not flicker)
  every(5000, async () => {
    let v;
    try { v = await api(`/api/project/${enc(name)}`); } catch (e) {
      needsBox.replaceChildren(h("h2", {}, "Needs you"), h("div", { class: "error" }, e.message));
      return;
    }
    desc.replaceChildren(v.description || "", v.writes.length ? " · writes " : "",
      ...v.writes.flatMap((w, i) => [i ? ", " : "", h("a", { class: "mono", href: `#/repos/${enc(w)}` }, w)]));
    const c = v.coordinator;
    coordInfo.textContent = `Coordinator · ${c.model ? shortModel(c.model) : "?"} / ${c.effort || "?"}` +
      (c.context_pct !== null && c.context_pct !== undefined ? ` · context ${c.context_pct}%` : "");
    chat.setStatus(c.status, c.session_id);
    const w = $("watcher");
    w.classList.toggle("hidden", v.watcher === undefined);
    w.classList.toggle("off", !v.watcher);
    w.textContent = v.watcher ? "Watcher running" : "Watcher stopped";
    renderNeeds(name, v, needsBox, dialogs);
    renderWorkers(name, v.workers, workersBox);
    renderLedger(name, v.streams, ledgerBox);
  });
  onLeave(() => { chat.close(); $("watcher").classList.add("hidden"); });
}

// ---- chat
// The chat list only ever grows: live items are appended at the bottom, older pages are put on top with the view
// anchored, and nothing is re-rendered on refresh. Markdown goes through CoordRender (marked + DOMPurify).
function md(text, breaks) {
  const R = window.CoordRender;
  if (!R) return h("p", { class: "pre" }, text);
  try { return R.renderMarkdown(text, { breaks }); } catch (e) { console.warn(e); return h("p", { class: "pre" }, text); }
}

function codeOf(text, lang, label) {
  const R = window.CoordRender;
  return R ? R.codeBlock(text, lang, { label }) : h("pre", {}, text);
}

function toolBodyContent(rec) {
  const it = rec.item;
  const out = [h("div", { class: "lbl" }, it.name)];
  out.push(it.command ? codeOf(it.command, "bash", "bash") : codeOf(it.input || "{}", "json", "input"));
  if (rec.result) {
    const r = rec.result;
    let text = r.text || "(empty)", lang = "", label = r.error ? "error" : "result";
    try { const v = JSON.parse(text); if (v && typeof v === "object") { text = JSON.stringify(v, null, 2); lang = "json"; } } catch (_) { /* plain text */ }
    out.push(codeOf(text, lang, label));
  } else {
    out.push(h("div", { class: "small muted" }, "no result yet"));
  }
  return out;
}

function chatPanel(name) {
  const C = window.CoordChat;
  const log = new C.ChatLog();
  const top = h("div", { class: "msgs-top" });
  const list = h("div", { class: "msgs-list" });
  const msgs = h("div", { class: "msgs", role: "log", "aria-label": "Conversation" }, top, list);
  const pill = h("button", { type: "button", class: "newpill hidden" }, "New messages ↓");
  const status = h("div", { class: "chat-status" }, "Connecting…");
  const ta = h("textarea", { id: "msg", rows: "1", placeholder: "Ask the coordinator…" });
  const send = h("button", { type: "button", class: "btn-primary" }, "Send");
  const hint = h("div", { class: "composer-hint" }, "Enter sends · Shift+Enter new line");
  const el = h("section", { class: "chat", "aria-label": "Chat with the coordinator" },
    h("div", { class: "chat-body" }, msgs, pill), status,
    h("form", { class: "composer", onsubmit: (e) => e.preventDefault() },
      h("label", { for: "msg", class: "sr" }, "Message the coordinator"),
      h("div", { class: "composer-in" }, ta, hint), send));
  const tools = new Map(); // tool_use_id -> {item, chip, body, result, rendered}
  const tail = { run: null }; // the chip row new tool calls join at the bottom
  let stuck = true, unseen = 0, loadingOlder = false, coordStatus = null;

  // ---- building
  function addTool(it, state, target) {
    if (!state.run) {
      state.run = { row: h("div", { class: "chips" }), bodies: h("div", { class: "tool-bodies" }) };
      target.append(state.run.row, state.run.bodies);
    }
    const chip = h("button", { type: "button", class: "chip", title: it.summary || it.name, "aria-expanded": "false" },
      `${it.name}${it.summary ? " · " + it.summary : ""}`);
    const body = h("div", { class: "tool-body hidden" });
    const rec = { item: it, chip, body, result: null, rendered: false };
    chip.onclick = () => {
      const open = body.classList.toggle("hidden") === false;
      chip.classList.toggle("open", open);
      chip.setAttribute("aria-expanded", String(open));
      if (open && !rec.rendered) { body.replaceChildren(...toolBodyContent(rec)); rec.rendered = true; }
    };
    tools.set(it.id, rec);
    state.run.row.append(chip);
    state.run.bodies.append(body);
    const early = log.claim(it.id);
    if (early) attachResult(rec, early);
  }
  function attachResult(rec, r) {
    if (rec.result) return;
    rec.result = r;
    if (r.error) rec.chip.classList.add("err");
    if (rec.rendered) rec.body.replaceChildren(...toolBodyContent(rec)); // update in place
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
      if (it.kind === "user") target.append(h("div", { class: "bubble-user md" }, md(it.text, true)));
      else if (it.kind === "assistant") target.append(h("div", { class: "bubble-ai md" }, md(it.text, false)));
      else if (it.kind === "event") target.append(h("div", { class: "event" }, it.text + (it.ts ? ` · ${new Date(it.ts).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}` : "")));
      else continue;
      shown++;
    }
    return shown;
  }

  // ---- scrolling
  const toBottom = () => { msgs.scrollTop = msgs.scrollHeight; };
  const hidePill = () => { unseen = 0; pill.classList.add("hidden"); };
  function updateTop() {
    top.replaceChildren();
    if (loadingOlder) top.append(h("span", { class: "spin" }, "Loading older messages…"));
    else if (log.hasOlder()) top.append(h("button", { type: "button", class: "btn-link", onclick: () => loadOlder() }, "Load older messages"));
    else if (log.start === 0) top.append("Beginning of the conversation");
  }
  msgs.addEventListener("scroll", () => {
    stuck = C.atBottom(msgs.scrollTop, msgs.scrollHeight, msgs.clientHeight);
    if (stuck) hidePill();
    if (msgs.scrollTop < 150) loadOlder();
  });
  pill.onclick = () => { stuck = true; toBottom(); hidePill(); };
  if (window.ResizeObserver) {
    const ro = new ResizeObserver(() => { if (stuck) toBottom(); });
    ro.observe(msgs);
    ro.observe(list);
  }

  async function loadOlder() {
    if (loadingOlder || !log.hasOlder()) return;
    loadingOlder = true;
    updateTop();
    let ok = false;
    try {
      const d = await api(`/api/project/${enc(name)}/chat/older?session=${enc(log.session)}&before=${log.start}`);
      const frag = document.createDocumentFragment();
      render(log.fresh(d.items), { run: null }, frag);
      const oldTop = msgs.scrollTop, oldHeight = msgs.scrollHeight;
      list.prepend(frag);
      msgs.scrollTop = C.anchoredTop(oldTop, oldHeight, msgs.scrollHeight);
      log.start = d.start;
      ok = true;
    } catch (e) {
      toast(`Older messages: ${e.message}`, true);
    } finally {
      loadingOlder = false;
      updateTop();
    }
    // still at the top (an empty page, or a short view): keep going while there is more
    if (ok && log.hasOlder() && msgs.scrollTop < 150) setTimeout(loadOlder, 50);
  }

  // ---- live stream
  const es = new EventSource(`/api/project/${enc(name)}/chat`);
  es.addEventListener("reset", (e) => {
    const d = JSON.parse(e.data);
    if (d.session_id === log.session) return; // a reconnect: keep the list; ids filter the repeat
    list.replaceChildren(); tools.clear(); tail.run = null;
    log.reset(d.session_id, d.start);
    stuck = true; hidePill(); updateTop();
  });
  es.addEventListener("items", (e) => {
    const d = JSON.parse(e.data);
    const fresh = log.fresh(d.items);
    if (!fresh.length) return;
    const wasStuck = stuck;
    const shown = render(fresh, tail, list);
    if (wasStuck) toBottom();
    else if (shown) { unseen += shown; pill.textContent = `${unseen} new message${unseen === 1 ? "" : "s"} ↓`; pill.classList.remove("hidden"); }
    if (log.hasOlder() && msgs.scrollHeight <= msgs.clientHeight + 10) loadOlder(); // fill a short view
  });
  es.addEventListener("status", (e) => setStatus(JSON.parse(e.data).status));
  es.onerror = () => { status.className = "chat-status"; status.textContent = "Reconnecting to the transcript…"; coordStatus = null; };

  // ---- composer
  const PLACEHOLDER = "Ask the coordinator…";
  function grow() {
    ta.style.height = "auto";
    const cs = getComputedStyle(ta);
    const max = 8 * parseFloat(cs.lineHeight) + parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom) + 2;
    ta.style.height = `${Math.min(ta.scrollHeight + 2, max)}px`;
    ta.style.overflowY = ta.scrollHeight + 2 > max ? "auto" : "hidden";
  }
  ta.addEventListener("input", grow);
  function setStatus(s) {
    if (s === coordStatus) return;
    coordStatus = s;
    status.className = "chat-status";
    status.replaceChildren();
    const dialog = s === "blocked";
    ta.disabled = dialog || s === "not running";
    send.disabled = ta.disabled;
    ta.placeholder = dialog ? "The coordinator is at a dialog: answer it under Needs you first."
      : s === "not running" ? "The coordinator is not running: start it to chat." : PLACEHOLDER;
    hint.textContent = ta.disabled ? "Sending is off until then" : "Enter sends · Shift+Enter new line";
    if (s === "working") { status.classList.add("busy"); status.append("The coordinator is working… a message you send now is queued."); }
    else if (dialog) { status.classList.add("dialog"); status.append("The coordinator is at a dialog: answer it under Needs you."); }
    else if (s === "not running") {
      status.append("The coordinator is not running.", h("span", { class: "grow" }),
        h("button", { type: "button", class: "btn", onclick: startCoord }, "Start coordinator"));
    } else if (s === "unknown") status.append("Herdr is not reachable: status unknown.");
    else status.append(s === "idle" || s === "done" ? "The coordinator is idle." : `Coordinator: ${s}`);
  }
  async function startCoord(e) {
    e.target.disabled = true;
    try { const r = await api(`/api/project/${enc(name)}/start`, {}); toast(r.out || "started"); }
    catch (err) { toast(err.message, true); e.target.disabled = false; }
  }
  async function doSend() {
    const text = ta.value.trim();
    if (!text || ta.disabled) return;
    send.disabled = true;
    try { await api(`/api/project/${enc(name)}/send`, { text }); ta.value = ""; grow(); stuck = true; toBottom(); hidePill(); }
    catch (e) { toast(e.message, true); }
    finally { send.disabled = ta.disabled; ta.focus(); }
  }
  send.onclick = doSend;
  ta.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); doSend(); } });
  return { el, setStatus, close: () => es.close() };
}

// ---- needs you
function termLink(pane) {
  return h("button", { type: "button", class: "btn-link", onclick: () => { location.hash = `#/term/${enc(pane)}`; } }, "Open terminal");
}

function dialogCard(pane, title) {
  const screen = h("pre", { class: "screen" }, "reading the dialog…");
  const opts = h("div", { class: "row" });
  const keys = h("div", { class: "row" });
  const card = h("div", { class: "need amber" }, h("div", { class: "need-title" }, `${title} · dialog`), screen, opts, keys);
  const sendKeys = async (k) => {
    try { await api("/api/input", { pane, keys: [k] }); setTimeout(refresh, 400); } catch (e) { toast(e.message, true); }
  };
  for (const [label, k] of [["↑", "up"], ["↓", "down"], ["Enter", "enter"], ["Esc", "esc"]]) {
    keys.append(h("button", { type: "button", class: "btn-key", onclick: () => sendKeys(k), title: `send ${k}` }, label));
  }
  keys.append(termLink(pane));
  async function refresh() {
    let d;
    try { d = await api(`/api/dialog?pane=${enc(pane)}`); } catch (e) { screen.textContent = e.message; return; }
    const lines = d.lines.slice(-14);
    screen.textContent = lines.join("\n");
    screen.scrollTop = screen.scrollHeight;
    opts.replaceChildren();
    d.options.forEach((o, i) => {
      opts.append(h("button", {
        type: "button", class: i === 0 ? "btn-dark" : "btn", title: `option ${o.n}`,
        onclick: async (e) => {
          e.target.disabled = true;
          try { const r = await api("/api/answer", { pane, option: o.n }); toast(`Answered: ${r.label}`); }
          catch (err) { toast(err.message, true); }
          setTimeout(refresh, 500);
        },
      }, `${o.n}. ${o.label.length > 60 ? o.label.slice(0, 57) + "…" : o.label}`));
    });
  }
  refresh();
  return { card, refresh };
}

function renderNeeds(name, v, box, dialogs) {
  const n = v.needs;
  box.replaceChildren(h("h2", {}, "Needs you", n.count ? h("span", { class: "badge" }, n.count) : null));
  const seen = new Set();
  for (const d of n.dialogs) {
    const key = d.pane;
    seen.add(key);
    let rec = dialogs.get(key);
    if (!rec) { rec = dialogCard(d.pane, d.role === "coordinator" ? "Coordinator" : d.task); dialogs.set(key, rec); }
    else rec.refresh();
    box.append(rec.card);
  }
  for (const k of [...dialogs.keys()]) if (!seen.has(k)) dialogs.delete(k);
  for (const [list, label] of [[n.blocked, "blocked"], [n.failed, "failed"]]) {
    for (const t of list) {
      box.append(h("div", { class: "need amber" },
        h("div", { class: "need-title" }, `${t.task} · ${label}`),
        h("div", { class: "need-text" }, t.headline || t.title),
        h("div", { class: "row" }, t.pane ? termLink(t.pane) : null,
          h("span", { class: "small muted" }, "Tell the coordinator what to do in the chat."))));
    }
  }
  for (const t of n.todos) {
    const done = h("button", { type: "button", class: "btn" }, "Mark done");
    done.onclick = async () => {
      done.disabled = true;
      try { await api(`/api/project/${enc(name)}/todo-done`, { n: t.id }); toast(`Todo #${t.id} done`); done.closest(".need").remove(); }
      catch (e) { toast(e.message, true); done.disabled = false; }
    };
    const copy = t.cmd ? h("button", {
      type: "button", class: "btn", onclick: async () => {
        try { await navigator.clipboard.writeText(t.cmd); toast("Copied. Run it yourself, where it says."); }
        catch (_) { toast("Copy failed: select the command and copy it", true); }
      },
    }, "Copy command") : null;
    box.append(h("div", { class: "need" },
      h("div", { class: "need-title" }, `Todo #${t.id}${t.stream ? " · " + t.stream : ""}${t.task ? " · " + t.task : ""}${t.where ? " · on " + t.where : ""}`),
      h("div", { class: "need-text" }, t.text),
      t.cmd ? h("div", { class: "cmd" }, t.cmd) : null,
      h("div", { class: "row" }, copy, done)));
  }
  if (!n.count) box.append(h("div", { class: "empty" }, "Nothing needs you here."));
}

// ---- workers
function stateLabel(w) {
  if (w.live === "blocked") return ["waiting on you", "waiting"];
  const s = w.state;
  if (s === "running") {
    if (["idle", "done"].includes(w.live)) return ["stopped, no report", "waiting"];
    if (["exited", "gone", "replaced"].includes(w.live)) return [`worker ${w.live}`, "failed"];
    return ["working", "working"];
  }
  if (s === "blocked") return ["waiting on you", "waiting"];
  if (s === "ready_for_review") return ["ready for review", "ready"];
  if (s === "validated") return ["validated", "validated"];
  if (s === "failed") return ["failed", "failed"];
  return [s, "other"];
}

function renderWorkers(name, workers, box) {
  box.replaceChildren(h("h2", {}, "Workers"));
  if (!workers.length) box.append(h("div", { class: "empty" }, "No active workers."));
  for (const w of workers) {
    const [label, cls] = stateLabel(w);
    const pct = /(\d+)%/.exec(w.ctx || "");
    const meta = [w.model && w.model !== "-" ? `${shortModel(w.model)} / ${w.effort}` : null,
      w.ctx && w.ctx !== "-" ? `context ${w.ctx}` : null, fmtDuration(w.runtime_s)].filter(Boolean).join(" · ");
    const base = `/api/project/${enc(name)}/task/${enc(w.task)}`;
    const links = h("div", { class: "links" },
      w.review ? h("span", { class: "meta" }, `Review ${w.review}`) : null,
      w.has_result ? h("button", { type: "button", onclick: () => openText(`${w.task}: result.md`, `${base}/result`) }, "result") : null,
      w.has_review ? h("button", { type: "button", onclick: () => openText(`${w.task}: review`, `${base}/review`) }, "review") : null,
      w.has_diff ? h("button", { type: "button", onclick: () => openText(`${w.task}: diff`, `${base}/diff`, true) }, "diff") : null,
      w.pane ? h("button", { type: "button", onclick: () => { location.hash = `#/term/${enc(w.pane)}`; } }, "Open terminal") : null);
    box.append(h("div", { class: "worker" },
      h("div", { class: "row" }, h("span", { class: "name" }, w.task), h("span", { class: "grow" }), h("span", { class: `state ${cls}` }, label)),
      meta ? h("div", { class: "meta" }, meta) : null,
      pct ? h("div", { class: "bar" }, h("div", { style: `width:${Math.min(100, +pct[1])}%` })) : null,
      w.headline ? h("div", { class: "meta" }, w.headline) : h("div", { class: "meta" }, w.title),
      links));
  }
}

// ---- ledger
function renderLedger(name, streams, box) {
  box.replaceChildren(h("h2", {}, "Ledger"));
  if (!streams.length) box.append(h("div", { class: "empty" }, "No streams."));
  for (const s of streams.slice(0, 4)) {
    box.append(h("div", { class: "col" },
      h("div", { class: "sect" }, s.name),
      s.state ? h("div", { class: "ledger-text" }, s.state) : null,
      s.next ? h("div", { class: "ledger-text" }, h("b", {}, "Next: "), s.next) : null,
      h("div", {}, h("button", { type: "button", class: "btn-link", onclick: () => openText(`Ledger: ${s.name}`, `/api/project/${enc(name)}/stream/${enc(s.name)}`) }, "Open ledger"))));
  }
}

// ---------------------------------------------------------------- terminal
function pageTerminals() {
  setCrumb("Terminals");
  const list = h("div", { class: "termlist" });
  app.replaceChildren(h("div", { class: "page" }, h("div", { class: "page-main" },
    h("div", {}, h("h1", {}, "Terminals"), h("p", { class: "lead" }, "Every coordinator and active worker pane. Open one to watch it and type into it.")), list)));
  every(5000, async () => {
    const { panes } = await api("/api/panes");
    list.replaceChildren();
    if (!panes.length) list.append(h("div", { class: "empty" }, "No coordinator or worker panes in any registry."));
    for (const p of panes) {
      list.append(h("a", { href: `#/term/${enc(p.pane)}` },
        h("b", {}, p.project), h("span", {}, p.role === "coordinator" ? "coordinator" : p.task),
        h("span", { class: "grow" }), h("span", { class: "mono small muted" }, p.pane),
        h("span", { class: "small muted" }, p.live ? (p.status || "no agent") : "pane gone")));
    }
  });
}

function pageTerm(pane) {
  setCrumb("Terminal");
  const who = h("span", { class: "who" }, pane);
  const mode = h("select", { class: "btn", "aria-label": "stream mode" }, h("option", { value: "observe" }, "observe"), h("option", { value: "poll" }, "poll"));
  const stat = h("span", { class: "small muted" });
  const termEl = h("div", { id: "term" });
  const keyBtn = (label, k) => h("button", { type: "button", class: "btn-key", onclick: () => sendKeys([k]) }, label);
  const bar = h("div", { class: "termbar" },
    h("button", { type: "button", class: "btn", onclick: () => history.back() }, "← Back"), who,
    h("span", { class: "typing" }, "Typing goes to this pane"),
    h("span", { class: "grow" }), keyBtn("↑", "up"), keyBtn("↓", "down"), keyBtn("Enter", "enter"),
    keyBtn("Esc", "esc"), keyBtn("Tab", "tab"), keyBtn("Ctrl-C", "ctrl+c"), mode, stat);
  app.replaceChildren(h("div", { class: "termpage" }, bar, termEl));

  const term = new Terminal({ scrollback: 3000, fontSize: 13, fontFamily: "'JetBrains Mono', ui-monospace, monospace", cursorBlink: true });
  const fit = new FitAddon.FitAddon();
  term.loadAddon(fit);
  term.open(termEl);
  fit.fit();
  const onResize = () => fit.fit();
  window.addEventListener("resize", onResize);
  let es = null;
  function connect() {
    if (es) es.close();
    term.reset();
    es = new EventSource(`/api/term?pane=${enc(pane)}&mode=${mode.value}&cols=${term.cols}&rows=${term.rows}`);
    es.addEventListener("hello", (e) => {
      const d = JSON.parse(e.data);
      who.textContent = `${d.project} · ${d.role === "coordinator" ? "coordinator" : d.task} · ${pane}`;
    });
    es.addEventListener("mode", (e) => { const d = JSON.parse(e.data); stat.textContent = d.mode + (d.reason ? ` (${d.reason})` : ""); });
    es.addEventListener("frame", (e) => { // poll mode: the visible screen as ANSI, repainted from home
      const f = JSON.parse(e.data);
      term.write("\x1b[H\x1b[2J" + f.text.replace(/\r?\n/g, "\r\n"));
    });
    es.addEventListener("bytes", (e) => { // observe mode: raw VT bytes
      const b = Uint8Array.from(atob(JSON.parse(e.data).b64), (c) => c.charCodeAt(0));
      term.write(b);
    });
    es.addEventListener("end", (e) => { stat.textContent = `ended: ${JSON.parse(e.data).reason}`; });
    es.onerror = () => { stat.textContent = "stream error (pane closed, or not allowed)"; };
  }
  mode.onchange = connect;
  connect();

  // Batch keystrokes for a few ms so a fast typist does not become one request per key.
  let pending = "", timer = null;
  const flush = async () => {
    const data = pending; pending = ""; timer = null;
    if (!data) return;
    try { await api("/api/input", { pane, data }); } catch (e) { toast(e.message, true); }
  };
  term.onData((d) => { pending += d; if (!timer) timer = setTimeout(flush, 15); });
  async function sendKeys(keys) {
    try { await api("/api/input", { pane, keys }); } catch (e) { toast(e.message, true); }
    term.focus();
  }
  term.focus();
  onLeave(() => { if (es) es.close(); window.removeEventListener("resize", onResize); term.dispose(); });
}

// ------------------------------------------------------------ new project
function pageNew() {
  setCrumb("New project");
  const f = { mode: "new", path: "", repo: "", name: "", description: "", what: "", prod: "", push: "" };
  const input = (id, key, attrs = {}) => {
    const el = h(attrs.rows ? "textarea" : "input", { id, class: "in" + (attrs.mono ? " mono" : ""), rows: attrs.rows, placeholder: attrs.placeholder || "" });
    el.addEventListener("input", () => { f[key] = el.value; if (key === "path" && !nameTouched) autoName(); replan(); });
    return el;
  };
  let nameTouched = false;
  const pathIn = input("path", "path", { mono: true, placeholder: "~/Projects/personal/my-project" });
  const nameIn = input("name", "name", { mono: true, placeholder: "my-project" });
  nameIn.addEventListener("input", () => { nameTouched = true; });
  const repoIn = input("repo", "repo", { mono: true, placeholder: "same as the project name" });
  function autoName() {
    const base = (f.path.split("/").filter(Boolean).pop() || "").toLowerCase().replace(/[^a-z0-9-]+/g, "-").replace(/^[^a-z]+/, "").slice(0, 32);
    nameIn.value = f.name = base;
  }
  const choice = (mode, title, sub) => {
    const radio = h("input", { type: "radio", name: "repo", value: mode, checked: f.mode === mode });
    const el = h("label", { class: "choice" + (f.mode === mode ? " on" : "") }, radio, h("span", {}, h("b", {}, title), h("br"), h("small", {}, sub)));
    radio.addEventListener("change", () => {
      f.mode = mode;
      document.querySelectorAll(".choice").forEach((c) => c.classList.toggle("on", c === el));
      replan();
    });
    return el;
  };
  const checks = h("div", { class: "col" });
  const cmds = h("div", { class: "cmds" }, "Fill in the folder and the name.");
  const note = h("div", { class: "note" });
  const createStart = h("button", { type: "button", class: "btn-primary", disabled: true }, "Create and start coordinator");
  const createOnly = h("button", { type: "button", class: "btn", style: "height:44px;padding:0 20px;border-radius:10px;font-size:14px", disabled: true }, "Create only");
  const stepsEl = h("ol", { class: "steps" }, h("li", { class: "on" }, "1 Repo"), h("li", {}, "2 Project"), h("li", {}, "3 Facts"), h("li", {}, "4 Start"));

  const form = h("form", { class: "page-main", onsubmit: (e) => e.preventDefault() },
    h("div", {}, h("h1", {}, "New project"), h("p", { class: "lead" }, "A project gets its own coordinator, inbox, todos and Herdr workspace. Each repo has one writer project.")),
    stepsEl,
    h("fieldset", { onfocusin: () => step(0) }, h("legend", {}, "Repo"),
      h("div", { class: "row" }, choice("new", "Create a new repo", "git init in a new folder"), choice("existing", "Use a folder I have", "registers it with coord")),
      h("label", { class: "f", for: "path" }, "Folder"), pathIn,
      h("label", { class: "f", for: "repo" }, "Repo name"), repoIn, checks),
    h("fieldset", { onfocusin: () => step(1) }, h("legend", {}, "Project"),
      h("div", { class: "row", style: "align-items:flex-start;gap:16px" },
        h("div", { class: "col", style: "flex:1 1 220px" }, h("label", { class: "f", for: "name" }, "Name"), nameIn),
        h("div", { class: "col", style: "flex:2 1 280px" }, h("label", { class: "f", for: "desc" }, "Description"), input("desc", "description", { placeholder: "One line" })))),
    h("fieldset", { onfocusin: () => step(2) }, h("legend", {}, "Project facts ", h("span", {}, "· what the coordinator knows before it reads a ledger")),
      h("label", { class: "f", for: "what" }, "What it is"), input("what", "what", { rows: 2 }),
      h("div", { class: "row", style: "align-items:flex-start;gap:16px" },
        h("div", { class: "col", style: "flex:1 1 240px" }, h("label", { class: "f", for: "env" }, "Production is"), input("env", "prod")),
        h("div", { class: "col", style: "flex:1 1 240px" }, h("label", { class: "f", for: "push" }, "Who pushes and deploys"), input("push", "push")))),
    h("div", { class: "row", style: "gap:12px" }, createStart, createOnly, h("a", { href: "#/" }, "Cancel")));
  const side = h("aside", { class: "page-side" },
    h("section", { class: "dark" }, h("h2", {}, "What will run"), cmds, note),
    h("section", { class: "card" }, h("h2", {}, "After it starts"),
      h("p", { class: "lead", style: "font-size:13px;color:var(--ink2)" }, "The project shows in the sidebar, with its coordinator chat open. Its Herdr workspace opens too, for when you want the terminal.")));
  app.replaceChildren(h("div", { class: "page" }, form, side));

  function step(i) { [...stepsEl.children].forEach((li, j) => li.classList.toggle("on", j === i)); }
  let planTimer = null, lastPlan = null, running = false;
  function body(start) { return { ...f, start, from: current.get() }; }
  function replan() { clearTimeout(planTimer); planTimer = setTimeout(plan, 250); }
  async function plan() {
    if (running) return;
    let p;
    try { p = await api("/api/new-project/plan", body(true)); } catch (e) { cmds.textContent = e.message; return; }
    lastPlan = p;
    if (!f.repo) repoIn.placeholder = p.repo || "same as the project name";
    checks.replaceChildren(...p.checks.map((c) => h("div", { class: "ok" }, c.text)),
      ...(f.path || f.name ? p.errors.map((e) => h("div", { class: "bad" }, e)) : []));
    cmds.textContent = p.steps.map((s) => s.display).join("\n");
    note.textContent = `The facts go into ${p.start_dir}/CLAUDE.md. Every coord step runs through the coord CLI; nothing runs until you press a button.`;
    createStart.disabled = createOnly.disabled = !p.ok;
  }
  async function create(start) {
    if (!lastPlan || !lastPlan.ok) return;
    running = true;
    createStart.disabled = createOnly.disabled = true;
    step(3);
    cmds.textContent = "Running…";
    try {
      const r = await api("/api/new-project/create", body(start));
      cmds.replaceChildren(...r.steps.flatMap((s) => [h("span", { class: s.ok ? "done" : "fail" }, `${s.ok ? "✓" : "✗"} ${s.display}`), "\n", s.out ? `  ${s.out.split("\n").slice(-3).join("\n  ")}\n` : ""]));
      if (r.ok) { toast(`Project ${r.project} created`); current.set(r.project); setTimeout(() => { location.hash = `#/p/${enc(r.project)}`; }, 1500); }
      else toast("A step failed: see What will run", true);
    } catch (e) { toast(e.message, true); }
    finally { running = false; }
  }
  createStart.onclick = () => create(true);
  createOnly.onclick = () => create(false);
}

// ------------------------------------------------------------------- repos
function pageRepos() {
  setCrumb("Repos");
  const from = current.get();
  const filter = h("input", { id: "filter", class: "in", placeholder: "Filter by repo or project", style: "width:240px" });
  const tbody = h("tbody");
  const detail = h("aside", { class: "page-side", "aria-label": "Selected repo" });
  const regBtn = h("button", { type: "button", class: "btn-primary", style: "height:40px" }, "+ Register repo");
  const regForm = h("div");
  app.replaceChildren(h("div", { class: "page", style: "max-width:none" },
    h("div", { class: "page-main", style: "gap:16px" },
      h("div", { class: "row", style: "align-items:flex-end;gap:12px" },
        h("div", { style: "flex:1 1 320px" }, h("h1", {}, "Repos"), h("p", { class: "lead" }, "Every repo has one writer project. Every other project can read it, and asks the writer for changes.")),
        h("label", { for: "filter", class: "sr" }, "Filter repos"), filter, regBtn),
      regForm,
      h("div", { style: "overflow-x:auto" }, h("table", { class: "t" },
        h("thead", {}, h("tr", {}, ...["Repo", "Path", "Kind", "Writer", "Shared paths"].map((c) => h("th", { scope: "col" }, c)))), tbody))),
    detail));
  let data = null, selected = decodeURIComponent((location.hash.split("/")[2] || ""));
  function draw() {
    const q = filter.value.trim().toLowerCase();
    tbody.replaceChildren();
    for (const r of data.repos) {
      if (q && !`${r.name} ${r.path} ${r.writer || ""}`.toLowerCase().includes(q)) continue;
      tbody.append(h("tr", { class: r.name === selected ? "sel" : "", onclick: () => { selected = r.name; draw(); } },
        h("th", { scope: "row", class: "mono" }, r.name), h("td", { class: "mono small muted" }, r.path),
        h("td", {}, r.kind), h("td", {}, r.writer ? h("span", { class: "writer" }, r.writer) : h("span", { class: "muted small" }, "no project")),
        h("td", { style: "text-align:right" }, r.shared_paths.length)));
    }
    drawDetail();
  }
  function drawDetail() {
    const r = data.repos.find((x) => x.name === selected);
    if (!r) { detail.replaceChildren(h("section", { class: "card" }, h("div", { class: "empty" }, "Select a repo."))); return; }
    const access = h("div", { class: "col" }, h("div", { class: "sect" }, "ACCESS BY PROJECT"),
      r.writer ? h("div", { class: "row" }, h("b", { class: "grow" }, r.writer), h("span", { class: "writer" }, "writes")) : h("div", { class: "small muted" }, "No project writes it yet."),
      h("div", { class: "row" }, h("span", { class: "grow" }, "every other project"), h("span", { class: "reads" }, "reads")));
    const shared = h("div", { class: "col" }, h("div", { class: "sect" }, "SHARED PATHS · ONE TASK AT A TIME"),
      r.shared_paths.length ? h("div", { class: "mono small", style: "line-height:1.7" }, r.shared_paths.join("\n")) : h("div", { class: "small muted" }, "none"));
    shared.lastChild.style.whiteSpace = "pre-wrap";
    const use = h("div", { class: "col" }, h("div", { class: "sect" }, "IN USE NOW"),
      r.in_use.length ? r.in_use.map((u) => h("div", { class: "small" }, `${u.project} · ${u.task} (${u.mode}) `, h("span", { class: "mono muted" }, u.branch))) : h("div", { class: "small" }, "No worktrees open"));
    const change = h("section", { class: "card" }, h("h2", {}, "Change access"));
    if (!from) change.append(h("p", { class: "lead", style: "font-size:13px" }, "Open a project first: requests go from the project you are viewing."));
    else if (!r.writer) change.append(h("p", { class: "lead", style: "font-size:13px" }, "No project writes this repo. A project takes it with coord project add <project> --write ", h("span", { class: "mono" }, r.name), "."));
    else if (r.writer === from) change.append(h("p", { class: "lead", style: "font-size:13px" }, h("b", {}, from), " writes ", r.name, ": its workers change it directly."));
    else {
      const ta = h("textarea", { class: "in", rows: "3", placeholder: `What should ${r.writer} change in ${r.name}?` });
      const btn = h("button", { type: "button", class: "btn-dark", style: "height:40px" }, `Ask ${r.writer} for a change`);
      const cmd = h("div", { class: "cmd" });
      const upd = () => { cmd.textContent = `COORD_PROJECT=${from} coord ask ${r.writer} "${ta.value.trim() || "…"}"`; };
      ta.addEventListener("input", upd); upd();
      btn.onclick = async () => {
        btn.disabled = true;
        try { const res = await api(`/api/project/${enc(from)}/ask`, { writer: r.writer, text: ta.value }); toast(res.out || "sent"); ta.value = ""; upd(); }
        catch (e) { toast(e.message, true); }
        finally { btn.disabled = false; }
      };
      change.append(h("p", { class: "lead", style: "font-size:13px;color:var(--ink2)" }, "Viewing from ", h("b", {}, from), `. It reads ${r.name}; changes go to ${r.writer}'s coordinator.`), ta, cmd, btn);
    }
    detail.replaceChildren(h("section", { class: "card", style: "gap:12px" },
      h("div", { class: "row", style: "align-items:baseline" }, h("h2", { class: "mono", style: "font-size:16px;font-weight:500" }, r.name), h("span", { class: "small muted" }, r.kind)),
      h("div", { class: "mono small muted" }, r.path), access, shared, use), change);
  }
  regBtn.onclick = () => {
    if (regForm.firstChild) { regForm.replaceChildren(); return; }
    const name = h("input", { class: "in mono", placeholder: "repo name", "aria-label": "repo name" });
    const path = h("input", { class: "in mono", placeholder: "/absolute/path/to/repo", "aria-label": "path", style: "flex:2 1 300px" });
    const kind = h("select", { class: "in", "aria-label": "kind" }, h("option", { value: "repo" }, "repo"), h("option", { value: "monorepo" }, "monorepo"));
    const shared = h("textarea", { class: "in mono", rows: "2", placeholder: "shared paths, one per line (lockfiles are found automatically)", "aria-label": "shared paths" });
    const cmd = h("div", { class: "cmd" });
    const sharedList = () => shared.value.split("\n").map((s) => s.trim()).filter(Boolean);
    const upd = () => {
      cmd.textContent = `${from ? `COORD_PROJECT=${from} ` : ""}coord repo add ${name.value || "<name>"} ${path.value || "<path>"} --kind ${kind.value}` +
        sharedList().map((s) => ` --shared ${s}`).join("");
    };
    [name, path, kind, shared].forEach((el) => el.addEventListener("input", upd)); upd();
    const go = h("button", { type: "button", class: "btn-dark" }, "Register");
    go.onclick = async () => {
      go.disabled = true;
      try {
        const r = await api("/api/repos/register", { from, name: name.value.trim(), path: path.value.trim(), kind: kind.value, shared: sharedList() });
        toast(r.out || "registered"); regForm.replaceChildren(); selected = name.value.trim(); load();
      } catch (e) { toast(e.message, true); }
      finally { go.disabled = false; }
    };
    regForm.replaceChildren(h("section", { class: "card" }, h("h2", {}, "Register a repo"),
      h("div", { class: "row" }, name, path, kind), shared, h("div", { class: "small muted" }, "What will run:"), cmd, h("div", { class: "row" }, go)));
  };
  filter.addEventListener("input", draw);
  async function load() {
    try { data = await api("/api/repos"); } catch (e) { tbody.replaceChildren(h("tr", {}, h("td", { colspan: "5" }, h("div", { class: "error" }, e.message)))); return; }
    if (!selected && data.repos.length) selected = data.repos[0].name;
    draw();
  }
  load();
}

route();
