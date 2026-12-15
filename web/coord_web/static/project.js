// The project view (SPEC "Attention, workers and ledger"): title, five filter tiles, the worker list with its
// detail, the conversation and ledger, and from 1440 px the workspace queue and recent events. One poll of
// /api/project/<name> every 5 s feeds it; rows and the dialog wells are keyed, so focus and selection survive it.
"use strict";

import { api, effortOf, enc, every, fmtDuration, fmtTime, h, icon, menu, modelOf, onLeave, pctOf, region, replaceKeeping, shortModel, toast } from "./ui.js";
import { current, onOverview, refreshOverview, setNav, setSession, setWatcher, store, switchRows, totalNeeds } from "./shell.js";
import { chatPanel } from "./chat.js";
import {
  copyText, dialogScreen, keyButtons, openApproval, openDocs, openItem, openLedger, openTerminal, optionButtons,
  fillScreen, queueItems, screenPre,
} from "./overlays.js";

// stateLabel (SPEC table, top to bottom): [list label, full label, status class]
export function stateLabel(w) {
  if (w.live === "blocked") return ["Needs you", "Waiting on you", "wait"];
  const s = w.state;
  if (s === "running") {
    if (["idle", "done"].includes(w.live)) return ["Stopped, no report", "Stopped, no report", "wait"];
    if (["exited", "gone", "replaced"].includes(w.live)) { const t = `Worker ${w.live}`; return [t, t, "bad"]; }
    return ["Running", "Working", "live"];
  }
  if (s === "blocked") return ["Waiting on you", "Waiting on you", "wait"];
  if (s === "ready_for_review") return ["Ready for review", "Ready for review", ""];
  if (s === "validated") return ["Validated", "Validated", "pass"];
  if (s === "failed") return ["Failed", "Failed", "bad"];
  return [s || "Unknown", s || "Unknown", ""];
}

export function verdictOf(review) {
  if (!review) return null;
  const v = String(review).toUpperCase();
  return v === "PASS" ? ["Review PASS", "pass"] : v === "FAIL" ? ["Review FAIL", "bad"] : [`Review ${review}`, ""];
}

// One record per item: workers (joined to their dialog by pane), the coordinator's dialog, blocked / failed tasks
// without a worker row, and todos.
export function buildRecords(v) {
  const dlgByPane = new Map(v.needs.dialogs.filter((d) => d.role !== "coordinator").map((d) => [d.pane, d]));
  const workers = v.workers.map((w) => ({
    key: `w:${w.task}`, type: "worker", w,
    dialog: (w.pane && dlgByPane.get(w.pane)) || (w.live === "blocked" && w.pane ? { pane: w.pane, task: w.task, role: "worker" } : null),
  }));
  const byTask = new Map(workers.map((r) => [r.w.task, r]));
  const needs = [];
  const push = (r) => { if (!needs.some((x) => x.key === r.key)) needs.push(r); };
  for (const d of v.needs.dialogs) {
    if (d.role === "coordinator") push({ key: `c:${d.pane}`, type: "coord", dialog: d });
    else push(byTask.get(d.task) || { key: `w:${d.task}`, type: "task", entry: d, dialog: d, label: ["Needs you", "Waiting on you", "wait"] });
  }
  for (const t of v.needs.blocked) push(byTask.get(t.task) || { key: `w:${t.task}`, type: "task", entry: t, label: ["Waiting on you", "Waiting on you", "wait"] });
  for (const t of v.needs.failed) push(byTask.get(t.task) || { key: `w:${t.task}`, type: "task", entry: t, label: ["Failed", "Failed", "bad"] });
  for (const t of v.needs.todos) push({ key: `t:${t.id}`, type: "todo", todo: t });
  const all = [...workers.filter((r) => r.dialog), ...workers.filter((r) => !r.dialog)];
  return {
    all, needs,
    running: workers.filter((r) => stateLabel(r.w)[2] === "live"),
    review: workers.filter((r) => r.w.state === "ready_for_review"),
    validated: workers.filter((r) => r.w.state === "validated"),
  };
}

// The record selected by default: a pending dialog, then the first review candidate, then the first active worker.
export function defaultKey(filter, recs) {
  const list = recs[filter] || [];
  if (filter !== "all") return list.length ? list[0].key : null;
  const pick = list.find((r) => r.dialog) || list.find((r) => r.w.state === "ready_for_review")
    || list.find((r) => stateLabel(r.w)[2] === "live") || list[0];
  return pick ? pick.key : null;
}

const FILTERS = [["all", "All workers"], ["needs", "Needs you"], ["running", "Running"], ["review", "Ready for review"], ["validated", "Validated"]];

export function pageProject(main, name, view) {
  current.set(name);
  main.className = "page project-view";
  let v = null, recs = null, filter = "all";
  const chosen = new Map(); // filter -> selected record key
  const dialogs = new Map(); // pane -> dialogScreen state, kept across refreshes
  const rowCache = new Map(); // key -> {el, sig}

  // ---- title
  const context = h("span", {}, "Project");
  const crumbs = h("p", { class: "context" }, "Projects", h("span", { "aria-hidden": "true" }, " / "), context);
  const writes = h("span", { class: "row" });
  const writesRegion = region(writes, `writes-${name}`);
  const switchBtn = h("button", { type: "button", class: "btn switch" }, h("span", {}, "Switch project"), icon("down"));
  menu(switchBtn, () => [switchRows(name), h("div", { class: "branch" }, h("a", { class: "btn plain", href: "#/new" }, icon("plus"), "New project"))], { wide: true, label: "Switch project" });
  const title = h("header", { class: "page-title" }, h("div", {}, crumbs, h("h1", {}, name)), h("div", { class: "row" }, writes, switchBtn));
  const compact = h("nav", { class: "panel compact-links", "aria-label": "Project" },
    h("a", { href: `#/p/${enc(name)}` }, "Overview"), h("a", { href: `#/p/${enc(name)}/chat` }, "Coordinator"), h("a", { href: `#/p/${enc(name)}/ledger` }, "Ledger"));

  // ---- tiles
  const tileNums = {};
  const tiles = h("div", { class: "tiles", role: "radiogroup", "aria-label": "Filter workers" }, FILTERS.map(([key, label]) => {
    const input = h("input", { type: "radio", name: `filter-${name}`, value: key, checked: key === filter, "aria-controls": "workers" });
    input.addEventListener("change", () => { if (input.checked) { filter = key; draw(); } });
    tileNums[key] = h("span", { class: "num" + (key === "needs" ? " wait" : "") }, "–");
    return h("label", { class: "panel tile" }, input, label, tileNums[key]);
  }));

  // ---- list and detail
  const listCount = h("span", { class: "meta" });
  const set = h("div", { class: "task-set", role: "radiogroup", "aria-label": "All workers" });
  const listFoot = h("footer", { class: "row apart meta", hidden: true });
  const listRegion = region(set, `workers-${name}`), footRegion = region(listFoot, `workers-foot-${name}`);
  const list = h("section", { class: "panel task-list", id: "workers", "aria-labelledby": "worker-title" },
    h("header", { class: "heading" }, h("h2", { id: "worker-title" }, "Workers", listCount),
      h("span", { class: "metric ctx" }, "Context"), h("span", { class: "metric" }, "Runtime"), h("span", {}, "Status")),
    set, listFoot);
  const selection = h("div", { class: "selection", "aria-live": "polite" });
  const detailRegion = region(selection, `detail-${name}`);
  const needsSection = h("section", { id: "needs", "aria-label": "Project activity" }, tiles, h("div", { class: "split" }, list, selection));

  // ---- conversation and ledger
  const expand = h("a", { class: "btn plain end" });
  const chat = chatPanel(name, {
    expandLink: expand,
    onDialog: () => { const d = v && v.needs.dialogs.find((x) => x.role === "coordinator"); if (d) openApproval(name, d); },
    onReset: () => {},
  });
  const ledgerCount = h("span", { class: "meta end" });
  const ledgerBody = h("div");
  const ledgerRegion = region(ledgerBody, `ledger-${name}`);
  const ledger = h("section", { class: "panel ledger", id: "ledger", tabindex: "-1", "aria-labelledby": `ledger-title-${name}` },
    h("header", { class: "heading" }, h("h2", { id: `ledger-title-${name}` }, "Ledger"), ledgerCount), ledgerBody);
  const expanded = new Map(); // stream -> open
  const convo = h("div", { class: "split conversation-row" }, chat.el, ledger);

  // ---- right column
  const queueNum = h("span", { class: "num" }, "–");
  const queueSub = h("span", { class: "meta" });
  const queueRows = h("div", { class: "queue-rows" });
  const eventsList = h("ol", { class: "event-list", tabindex: "0", "aria-label": "Latest project events" });
  const queueRegion = region(queueRows, `queue-${name}`), eventsRegion = region(eventsList, `events-${name}`);
  const feed = h("aside", { class: "side-feed", "aria-label": "Workspace requests and project events" },
    h("section", { class: "panel queue", "aria-labelledby": `queue-title-${name}` },
      h("header", { class: "heading" }, h("div", {}, h("h2", { id: `queue-title-${name}` }, "Needs you"), queueSub), queueNum), queueRows),
    h("section", { class: "panel events", "aria-label": "Recent project events" },
      h("header", { class: "heading" }, h("h2", {}, "Recent events"), h("span", { class: "meta" }, name)), eventsList));

  const status = h("p", { class: "page-status", role: "status" }, "Loading the project…");
  const statusRegion = region(status, `status-${name}`);
  main.replaceChildren(title, status, compact, needsSection, convo, feed);

  // ---------------------------------------------------------------- drawing
  function rowFor(r) {
    let id, ttl, ctx = null, rt = null, lab, verdict = null;
    if (r.type === "worker") {
      const w = r.w;
      id = `${name} / ${w.task}`; ttl = w.title; lab = stateLabel(w);
      const p = pctOf(w.ctx); ctx = p === null ? null : `${p}%`; rt = fmtDuration(w.runtime_s);
      verdict = verdictOf(w.review);
    } else if (r.type === "coord") { id = `${name} / coordinator`; ttl = "Coordinator dialog"; lab = ["Needs you", "", "wait"]; }
    else if (r.type === "todo") { id = `Todo #${r.todo.id}${r.todo.stream ? " · " + r.todo.stream : ""}`; ttl = r.todo.text; lab = ["Todo", "", ""]; }
    else { id = `${name} / ${r.entry.task}`; ttl = r.entry.headline || r.entry.title; lab = r.label; }
    // context and run time change on every poll: they stay out of the signature and are written in place
    const sig = JSON.stringify([id, ttl, lab, verdict]);
    const cached = rowCache.get(r.key);
    if (cached && cached.sig === sig) {
      cached.ctx.textContent = ctx || "–";
      cached.rt.textContent = rt || "–";
      return cached.el;
    }
    const ctxText = document.createTextNode(ctx || "–"), rtText = document.createTextNode(rt || "–");
    const input = h("input", { type: "radio", name: `worker-${name}`, value: r.key, "aria-controls": "worker-detail" });
    input.addEventListener("change", () => { if (input.checked) { chosen.set(filter, r.key); drawDetail(); } });
    const el = h("label", { class: "task", "data-key": r.key }, input,
      h("span", {}, h("span", { class: "id" }, id), h("b", {}, ttl)),
      h("span", { class: "metric ctx" }, h("span", { class: "sr" }, "Context "), ctxText),
      h("span", { class: "metric" }, h("span", { class: "sr" }, "Runtime "), rtText),
      h("span", { class: "life" }, h("span", { class: `status ${lab[2]}` }, lab[0]), verdict ? h("span", { class: `verdict ${verdict[1]}` }, verdict[0]) : null));
    rowCache.set(r.key, { el, sig, ctx: ctxText, rt: rtText });
    return el;
  }

  function selected() {
    const rows = recs[filter] || [];
    let key = chosen.get(filter);
    if (!rows.some((r) => r.key === key)) { key = defaultKey(filter, recs); if (key) chosen.set(filter, key); else chosen.delete(filter); }
    return rows.find((r) => r.key === key) || null;
  }

  function drawList() {
    const rows = recs[filter] || [];
    const els = rows.map(rowFor);
    const keys = new Set(rows.map((r) => r.key));
    for (const k of [...rowCache.keys()]) if (!keys.has(k)) rowCache.delete(k);
    const same = els.length === set.children.length && els.every((el, i) => set.children[i] === el);
    if (!same && rows.length) replaceKeeping(set, els);
    set.setAttribute("aria-label", FILTERS.find((f) => f[0] === filter)[1]);
    const sel = selected();
    for (const input of set.querySelectorAll("input")) input.checked = !!sel && input.value === sel.key;
    if (!rows.length) {
      const msg = { all: "No active workers.", needs: "Nothing needs you here.", running: "No worker is running.", review: "Nothing is ready for review.", validated: "No validated work on the board." }[filter];
      listRegion.render(`empty:${msg}`, () => [h("p", { class: "empty" }, msg)]);
    } else listRegion.reset();
    listCount.textContent = filter === "all" ? ` · ${v.workers.length}` : "";
    listFoot.hidden = filter === "all";
    const total = filter === "needs" ? v.needs.count : rows.length;
    const footText = filter === "needs" ? `${total} item${total === 1 ? " needs" : "s need"} you` : `Showing ${rows.length} of ${v.workers.length} workers`;
    footRegion.render(footText, () => [h("span", {}, footText), h("button", { type: "button", class: "btn text", onclick: showAll }, "Show all")]);
  }

  function showAll() {
    filter = "all";
    chosen.clear();
    tiles.querySelector('input[value="all"]').checked = true;
    draw();
    tiles.querySelector('input[value="all"]').focus();
  }

  function dialogState(pane) {
    let st = dialogs.get(pane);
    if (!st) {
      st = dialogScreen(pane);
      st.listeners.add(() => drawDetail());
      dialogs.set(pane, st);
      st.refresh();
    }
    return st;
  }

  function docsOf(w) {
    const out = [];
    const ready = w.state === "ready_for_review";
    if (ready && w.has_review) out.push({ key: "review", label: "Review" });
    if (w.has_result) out.push({ key: "result", label: "Result" });
    if (!ready && w.has_review) out.push({ key: "review", label: "Review" });
    if (w.has_diff) out.push({ key: "diff", label: "Diff" });
    return out;
  }

  function facts(model, effort, elapsed, ctx) {
    const m = modelOf(model), e = effortOf(effort);
    const left = m ? `${m.text}${m.verified ? " ✓" : ""} / ${e ? e.text + (e.verified ? " ✓" : "") : "?"}` : null;
    const pct = pctOf(ctx);
    const rows = [];
    if (left || elapsed) rows.push(h("div", { class: "row meta apart" }, h("span", {}, left || ""), elapsed ? h("span", { class: "elapsed" }, `${elapsed} elapsed`) : null));
    if (ctx && ctx !== "-") {
      rows.push(h("div", { class: "usage meta" }, "Context",
        pct !== null ? h("span", { class: "meter", "aria-hidden": "true" }, h("span", { style: `width:${pct}%` })) : null,
        h("span", { class: "ctx-value" }, ctx)));
    }
    return rows.length ? h("div", { class: "facts" }, rows) : null;
  }

  function well(cls, heading, ...kids) {
    return h("section", { class: `result${cls === "approval" ? " approval" : ""}` }, h("h4", { class: cls === "approval" ? "wait" : cls }, heading), kids);
  }

  function approvalWell(pane) {
    const st = dialogState(pane);
    return well("approval", "Waiting on you: dialog", screenPre(st),
      st.lines && !st.options.length && !st.error ? h("p", { class: "meta" }, "No numbered choices recognised: use Dialog & keys.") : null,
      st.sent ? h("p", { class: "feedback", role: "status" }, `Option ${st.sent} sent`) : null);
  }

  function detailFor(r) {
    const headBits = [], foot = [], menuRows = [];
    let heading, statusLab, body;
    if (!r) {
      const msg = { all: "No worker selected.", needs: "Nothing needs you here.", running: "No worker is running.", review: "Nothing is ready for review.", validated: "No validated work on the board." }[filter];
      return h("article", { class: "worker-detail panel", id: "worker-detail" }, h("header", { class: "heading" }, h("h2", {}, "Details")), h("div", { class: "body" }, h("p", { class: "empty" }, msg)));
    }
    const term = (pane, label = "Terminal", cls = "btn text") => h("button", { type: "button", class: cls, onclick: () => openTerminal(pane) }, label);
    const tell = () => h("button", { type: "button", class: "btn", onclick: () => chat.focusComposer() }, "Tell the coordinator");
    if (r.type === "worker") {
      const w = r.w;
      const [, full, cls] = stateLabel(w);
      heading = w.task; statusLab = [full, cls];
      const verdict = verdictOf(w.review);
      const docs = docsOf(w);
      const elapsed = fmtDuration(w.runtime_s);
      let wl;
      if (r.dialog) {
        wl = approvalWell(r.dialog.pane);
        const st = dialogState(r.dialog.pane);
        foot.push(...optionButtons(st, true), h("button", { type: "button", class: "btn text", onclick: () => openApproval(name, r.dialog) }, "Dialog & keys"));
      } else if (w.state === "running" && cls === "live") {
        wl = well("live", "Latest report", h("p", {}, w.headline || "No report yet."));
        if (w.pane) foot.push(term(w.pane, "Open terminal", "btn primary"));
        foot.push(h("a", { class: "btn", href: `#/p/${enc(name)}/chat` }, "Go to chat"));
      } else if (w.state === "ready_for_review") {
        wl = verdict ? well(verdict[1], verdict[1] === "pass" ? "Review passed" : verdict[1] === "bad" ? "Review failed" : verdict[0], h("p", {}, w.headline || w.title))
          : well("", "Ready for review", h("p", {}, w.headline || w.title));
      } else if (w.state === "validated") {
        wl = well("pass", "Validated result", h("p", {}, w.headline || w.title));
      } else {
        wl = well(cls, full, h("p", {}, w.headline || "No report."), cls === "wait" || cls === "bad" ? h("p", { class: "meta" }, "Tell the coordinator what to do in the chat.") : null);
        if (w.pane) foot.push(term(w.pane, "Open terminal", "btn"));
        foot.push(tell());
      }
      if (!r.dialog && !(w.state === "running" && cls === "live") && foot.length === 0) {
        docs.forEach((d, i) => foot.push(h("button", { type: "button", class: i === 0 ? "btn primary" : "btn", onclick: () => openDocs(name, w.task, docs, d.key, w.pane) }, d.label)));
        if (w.pane) foot.push(term(w.pane));
      }
      for (const d of docs) menuRows.push(() => h("button", { type: "button", class: "item", onclick: () => openDocs(name, w.task, docs, d.key, w.pane) }, `Open ${d.label.toLowerCase()}`));
      if (w.pane) menuRows.push(() => h("button", { type: "button", class: "item", onclick: () => openTerminal(w.pane) }, "Open terminal"));
      body = [h("div", {}, h("h3", {}, w.title), verdict && r.dialog ? h("p", { class: `meta ${verdict[1]}` }, verdict[0]) : null), wl, facts(w.model, w.effort, elapsed, w.ctx)];
    } else if (r.type === "coord") {
      heading = "coordinator"; statusLab = ["Waiting on you", "wait"];
      const st = dialogState(r.dialog.pane);
      const c = v.coordinator;
      body = [h("div", {}, h("h3", {}, "The coordinator is at a dialog"), h("p", {}, "Chat is off until it is answered.")), approvalWell(r.dialog.pane),
        facts(c.model, c.effort, null, c.context_pct !== null && c.context_pct !== undefined ? `${c.context_pct}%` : null)];
      foot.push(...optionButtons(st, true), h("button", { type: "button", class: "btn text", onclick: () => openApproval(name, r.dialog) }, "Dialog & keys"));
      menuRows.push(() => h("button", { type: "button", class: "item", onclick: () => openTerminal(r.dialog.pane) }, "Open terminal"));
    } else if (r.type === "todo") {
      const t = r.todo;
      heading = `Todo #${t.id}`; statusLab = ["Todo", ""];
      const meta = [t.stream ? `Stream ${t.stream}` : null, t.task ? `task ${t.task}` : null].filter(Boolean).join(" · ");
      body = [h("div", {}, h("h3", {}, t.text), meta ? h("p", { class: "meta" }, meta) : null),
        t.cmd ? well("", "Command", h("pre", { class: "cmd", tabindex: "0" }, t.cmd), t.where ? h("p", { class: "meta" }, `Run it ${t.where === "here" ? "here, on this machine" : `on ${t.where}`}.`) : null)
          : well("", "Nothing to run", h("p", {}, "Do it, then mark it done."))];
      if (t.cmd) foot.push(h("button", { type: "button", class: "btn", onclick: () => copyText(t.cmd, "Command copied. Run it yourself, where it says.") }, "Copy command"));
      const done = h("button", { type: "button", class: "btn primary" }, "Mark done");
      done.onclick = async () => {
        done.disabled = true;
        try { await api(`/api/project/${enc(name)}/todo-done`, { n: t.id }); toast(`Todo #${t.id} marked done`); refresh(); refreshOverview(); }
        catch (e) { toast(e.message, true); done.disabled = false; }
      };
      foot.push(done);
    } else {
      const t = r.entry;
      heading = t.task; statusLab = [r.label[1], r.label[2]];
      body = [h("div", {}, h("h3", {}, t.title)),
        r.dialog ? approvalWell(r.dialog.pane) : well(r.label[2], r.label[1], h("p", {}, t.headline || "No report."), h("p", { class: "meta" }, "Tell the coordinator what to do in the chat."))];
      if (r.dialog) {
        const st = dialogState(r.dialog.pane);
        foot.push(...optionButtons(st, true), h("button", { type: "button", class: "btn text", onclick: () => openApproval(name, r.dialog) }, "Dialog & keys"));
      } else {
        if (t.pane) foot.push(term(t.pane, "Open terminal", "btn"));
        foot.push(tell());
      }
    }
    headBits.push(h("h2", {}, heading), h("span", { class: `status ${statusLab[1]}` }, statusLab[0]));
    if (menuRows.length) {
      const more = h("button", { type: "button", class: "btn icon", "aria-label": `Actions for ${heading}` }, icon("more"));
      menu(more, () => [h("div", { class: "label" }, "Worker actions"), ...menuRows.map((f) => f())], { label: "Worker actions" });
      headBits.push(more);
    }
    return h("article", { class: "worker-detail panel", id: "worker-detail", "aria-label": `${heading} details` },
      h("header", { class: "heading" }, headBits), h("div", { class: "body" }, body),
      foot.length ? h("footer", {}, foot) : null);
  }

  // The detail redraws when what it shows changes; the worker's run time ticks on every poll and is written into
  // its text in place, so a poll does not rebuild the panel (focus, scroll and menus stay).
  function drawDetail() {
    const r = selected();
    const st = r && r.dialog ? dialogs.get(r.dialog.pane) : null;
    // run time, context and the dialog's screen change on every poll: kept out of the signature, written in place
    const stable = r && r.w ? { ...r, w: { ...r.w, runtime_s: null, ctx: r.w.ctx && r.w.ctx !== "-" ? "set" : r.w.ctx } } : r;
    const coord = r && r.type === "coord" ? { ...v.coordinator, context_pct: null, ctx: null, runtime_s: null } : null;
    detailRegion.render(JSON.stringify([filter, stable, st ? [!!st.lines, st.options, st.error, st.sent] : null, coord]),
      () => [detailFor(r)]);
    const w = r && r.w;
    const elapsed = selection.querySelector(".elapsed");
    if (elapsed && w) elapsed.textContent = `${fmtDuration(w.runtime_s)} elapsed`;
    const cp = v.coordinator.context_pct;
    const ctx = w ? w.ctx : coord && cp !== null && cp !== undefined ? `${cp}%` : null;
    const val = selection.querySelector(".ctx-value"), bar = selection.querySelector(".usage .meter > span");
    if (val && ctx) val.textContent = ctx;
    if (bar && pctOf(ctx) !== null) bar.style.width = `${pctOf(ctx)}%`;
    const pre = selection.querySelector(".approval pre");
    if (pre && st) fillScreen(pre, st);
  }

  function drawLedger() {
    const streams = v.streams.slice(0, 4);
    ledgerCount.textContent = v.streams.length ? `${v.streams.length} stream${v.streams.length === 1 ? "" : "s"}` : "";
    ledgerRegion.render(JSON.stringify(streams), () => !streams.length ? [h("p", { class: "empty" }, "No streams yet.")] : streams.map((s, i) => {
      const open = expanded.has(s.name) ? expanded.get(s.name) : (streams.length <= 2 || i === 0);
      const d = h("details", { class: "stream", open, "data-key": s.name },
        h("summary", {}, icon("right"), h("b", {}, s.name)),
        h("div", {}, s.state ? h("p", {}, s.state) : null,
          s.next ? h("p", {}, h("b", {}, "Next"), " · ", s.next) : null,
          s.decision ? h("p", {}, h("b", {}, "Decision"), " · ", s.decision) : null,
          !s.state && !s.next ? h("p", { class: "meta" }, "No state or next steps recorded.") : null,
          h("button", { type: "button", class: "btn text", "aria-label": `Open ${s.name} ledger`, onclick: () => openLedger(name, s.name) }, "Open ledger")));
      d.addEventListener("toggle", () => expanded.set(s.name, d.open));
      return d;
    }));
  }

  function drawEvents() {
    const ev = v.events || [];
    eventsRegion.render(JSON.stringify(ev), () => !ev.length ? [h("li", { class: "meta" }, "No recent events.")] : ev.map((e) => {
      const t = fmtTime(e.ts);
      // watcher texts start with their kind ("ready_for_review: ..."): the kind is shown as a label instead
      const text = String(e.text || "").replace(new RegExp(`^${e.kind}:\\s*`), "");
      const kind = e.kind.replace(/_/g, " ");
      return h("li", {}, h("div", { class: "row apart" }, h("span", { class: "mono" }, e.task || e.kind), t ? h("time", { datetime: e.ts }, t) : null),
        h("p", {}, e.task && !text.toLowerCase().startsWith(kind) ? h("span", { class: "meta" }, `${kind} · `) : null, text || kind));
    }));
  }

  function drawQueue() {
    const items = queueItems(store.data);
    const total = totalNeeds(store.data);
    const projects = new Set(items.map((q) => q.project));
    queueNum.textContent = store.data ? String(total) : "–";
    queueNum.classList.toggle("zero", !total);
    queueSub.textContent = store.data ? (total ? `Across ${projects.size} project${projects.size === 1 ? "" : "s"}` : "All clear") : "Loading…";
    queueRegion.render(JSON.stringify([store.error, !!store.data, items]), () => {
      const rows = [];
      if (store.error) rows.push(h("p", { class: "empty" }, `Refresh failed: ${store.error} `, h("button", { type: "button", class: "btn text", onclick: refreshOverview }, "Retry")));
      if (store.data && !items.length) rows.push(h("p", { class: "empty" }, "Nothing needs you in any project."));
      for (const q of items) {
        rows.push(h("button", { type: "button", class: "queue-row", "data-key": q.key, onclick: () => openItem(q) },
          h("span", { class: "summary" }, h("span", { class: "meta" }, h("span", {}, q.project), h("span", { class: `kind ${q.cls}` }, q.label)), h("b", {}, q.title)),
          icon("right")));
      }
      return rows;
    });
  }

  function drawHeader() {
    context.textContent = v.description || "Project";
    writesRegion.render(JSON.stringify(v.writes), () => v.writes.map((w) => h("a", { class: "btn plain writes", href: `#/repos/${enc(w)}` }, icon("repo"), `Writes ${w}`)));
  }

  function draw() {
    if (!v) return;
    recs = buildRecords(v);
    for (const [key] of FILTERS) tileNums[key].textContent = String(key === "needs" ? v.needs.count : recs[key].length);
    drawList();
    drawDetail();
  }

  // ---------------------------------------------------------------- view switching (overview / chat / ledger)
  let lastView = null;
  function setView(next) {
    const wasChat = lastView === "chat";
    lastView = next || "overview";
    main.classList.toggle("chat-open", lastView === "chat");
    expand.replaceChildren(...(lastView === "chat" ? [icon("left"), "Overview"] : ["Expand chat", icon("expand")]));
    expand.href = lastView === "chat" ? `#/p/${enc(name)}` : `#/p/${enc(name)}/chat`;
    for (const a of compact.querySelectorAll("a")) a.toggleAttribute("aria-current", false);
    compact.querySelectorAll("a")[{ overview: 0, chat: 1, ledger: 2 }[lastView] || 0].setAttribute("aria-current", "page");
    setNav(name, lastView, "project");
    if (v) setSession(v.coordinator);
    requestAnimationFrame(() => {
      chat.refit();
      if (lastView === "chat") { chat.el.scrollIntoView({ block: "start" }); chat.focusComposer(); }
      else if (lastView === "ledger") { ledger.scrollIntoView({ block: "start" }); ledger.focus({ preventScroll: true }); }
      else if (wasChat) { expand.focus({ preventScroll: true }); window.scrollTo({ top: 0 }); }
    });
  }
  setView(view);

  // ---------------------------------------------------------------- polling
  const refresh = every(5000, async () => {
    let next;
    try { next = await api(`/api/project/${enc(name)}`); } catch (e) {
      status.hidden = false;
      status.className = "page-status error";
      statusRegion.render(JSON.stringify([!!v, e.status, e.message]), () => e.status === 404
        ? [`No project named ${name}. `, h("a", { href: "#/" }, "Open another project")]
        : [v ? `Refresh failed (${e.message}); showing the last loaded state. ` : `Could not load ${name}: ${e.message} `,
          h("button", { type: "button", class: "btn text", onclick: () => refresh() }, "Retry")]);
      return;
    }
    status.hidden = true;
    statusRegion.reset();
    v = next;
    drawHeader();
    const c = v.coordinator;
    chat.setMeta(c);
    chat.setStatus(c.status);
    setSession(c);
    setWatcher(v.watcher);
    for (const d of v.needs.dialogs) { const st = dialogs.get(d.pane); if (st) st.refresh(); }
    for (const pane of [...dialogs.keys()]) if (!v.needs.dialogs.some((d) => d.pane === pane)) dialogs.delete(pane);
    draw();
    drawLedger();
    drawEvents();
  });
  const off = onOverview(drawQueue);
  drawQueue();
  onLeave(() => { off(); chat.close(); });
  return { key: `p:${name}`, update: (parts) => setView(parts[2]) };
}

export { keyButtons, shortModel };
