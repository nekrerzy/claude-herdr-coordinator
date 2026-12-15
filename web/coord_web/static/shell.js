// The frame around every page: the bar (health, theme, compact navigation) and the left rail (workspace links,
// projects with Need / Run / Ready, utilities, the coordinator in view). It owns the overview poll (every 5 s) that
// the rail, the cross-project queue and the inbox share.
"use strict";

import { $, api, brandMark, enc, h, icon, menu, region } from "./ui.js";

// ---------------------------------------------------------------- overview store
export const store = { data: null, error: null, at: 0 };
const listeners = new Set();
export function onOverview(fn) { listeners.add(fn); return () => listeners.delete(fn); }
export async function loadOverview() {
  try {
    store.data = await api("/api/overview");
    store.error = null;
    store.at = Date.now();
  } catch (e) {
    store.error = e.message; // keep the last valid figures; the views show a retry
  }
  for (const fn of [...listeners]) { try { fn(store); } catch (e) { console.warn(e); } }
  return store;
}
let pollTimer = null;
function poll() {
  clearTimeout(pollTimer);
  loadOverview().finally(() => { pollTimer = setTimeout(poll, 5000); });
}
export function refreshOverview() { poll(); }

export function totalNeeds(o) { return ((o && o.projects) || []).reduce((n, p) => n + (p.needs || 0), 0); }

// The project "Repos" and "New project" act from, and the one home opens.
export const current = {
  get: () => { try { return sessionStorage.getItem("coord.project"); } catch (_) { return null; } },
  set: (p) => { try { sessionStorage.setItem("coord.project", p); } catch (_) { /* private mode */ } },
};

// ---------------------------------------------------------------- shell
const els = {};
const regions = {};
let hooks = {};
let nav = { project: null, view: null, page: null };
let watcher; // undefined: no project in view

export function buildShell(h_) {
  hooks = h_;
  const themeRadio = (value, label, ico) => {
    const input = h("input", { type: "radio", name: "theme", value, "aria-label": label, checked: window.CoordTheme.current() === value });
    input.addEventListener("change", () => { if (input.checked) window.CoordTheme.set(value); });
    window.addEventListener("coord-theme", (e) => { input.checked = e.detail === value; });
    return h("label", { title: label }, input, icon(ico));
  };
  els.health = h("div", { class: "health", role: "status", "aria-label": "Connections" });
  els.mastNeeds = h("button", { type: "button", class: "btn mobile plain global", onclick: () => hooks.openInbox() },
    icon("inbox"), "Needs you ", h("strong", { class: "num" }, "–"));
  els.menuBtn = h("button", { type: "button", class: "btn icon mobile", "aria-label": "Workspace navigation" }, icon("list"));
  const mast = h("header", { class: "mast" }, els.menuBtn,
    h("a", { class: "brand", href: "#/", "aria-label": "Coord home" }, brandMark(), "Coord"),
    els.mastNeeds, els.health,
    h("div", { class: "theme", role: "radiogroup", "aria-label": "Theme" }, themeRadio("light", "Light theme", "sun"), themeRadio("dark", "Dark theme", "moon")));
  menu(els.menuBtn, () => [
    h("div", { class: "label" }, "Workspace"),
    h("button", { type: "button", class: "btn plain global", onclick: () => hooks.openInbox() }, icon("inbox"), "Needs you ", h("strong", { class: "end num" }, String(totalNeeds(store.data)))),
    nav.project ? h("a", { class: "btn plain", href: `#/p/${enc(nav.project)}` }, icon("grid"), "Overview") : null,
    nav.project ? h("a", { class: "btn plain", href: `#/p/${enc(nav.project)}/chat` }, icon("chat"), "Coordinator") : null,
    nav.project ? h("a", { class: "btn plain", href: `#/p/${enc(nav.project)}/ledger` }, icon("ledger"), "Ledger") : null,
    h("a", { class: "btn plain", href: "#/repos" }, icon("repo"), "Repos"),
    h("button", { type: "button", class: "btn plain", onclick: () => hooks.openTerminals() }, icon("terminal"), "Terminals"),
    h("div", { class: "branch" }, switchRows(nav.project), h("a", { class: "btn plain", href: "#/new" }, icon("plus"), "New project")),
    healthNodes(true),
  ], { wide: true, label: "Workspace", align: "start" });

  els.railNeeds = h("strong", { class: "end num" }, "–");
  els.linkOverview = h("a", { class: "btn plain" }, icon("grid"), "Overview");
  els.linkChat = h("a", { class: "btn plain" }, icon("chat"), "Coordinator");
  els.linkLedger = h("a", { class: "btn plain" }, icon("ledger"), "Ledger");
  els.projTotal = h("span", { class: "total" });
  els.projList = h("div", { class: "project-list" });
  els.projState = h("div", { class: "meta", role: "status" });
  els.newLink = h("a", { class: "btn text create", href: "#/new" }, icon("plus"), "New project");
  els.reposLink = h("a", { class: "btn plain", href: "#/repos" }, icon("repo"), "Repos");
  els.termBtn = h("button", { type: "button", class: "btn plain", onclick: () => hooks.openTerminals() }, icon("terminal"), "Terminals");
  els.session = h("section", { class: "panel session", "aria-label": "Current coordinator", hidden: true });
  const side = h("nav", { class: "side", "aria-label": "Workspace" },
    h("div", { class: "links" },
      h("button", { type: "button", class: "btn plain global", onclick: () => hooks.openInbox() }, icon("inbox"), "Needs you", els.railNeeds),
      els.linkOverview, els.linkChat, els.linkLedger),
    h("section", { class: "project-index", "aria-labelledby": "project-label" },
      h("header", { class: "side-label" }, h("h2", { id: "project-label" }, "Projects", els.projTotal), els.newLink),
      h("div", { class: "column-key", "aria-hidden": "true" }, h("span", {}, "Name"), h("span", { title: "Needs you" }, "Need"), h("span", { title: "Running" }, "Run"), h("span", { title: "Ready for review" }, "Ready")),
      els.projList, els.projState),
    h("div", { class: "utility" }, els.reposLink, els.termBtn),
    els.session);
  document.body.prepend(h("a", { class: "skip", href: "#main", onclick: (e) => { e.preventDefault(); $("main").focus(); } }, "Skip to main content"), mast, side);
  regions.health = region(els.health, "health");
  regions.projects = region(els.projList, "rail-projects");
  regions.projState = region(els.projState, "rail-state");
  regions.session = region(els.session, "session");
  onOverview(draw);
  poll();
}

function healthNodes(inMenu) {
  const out = [];
  if (watcher !== undefined) out.push(h("span", {}, h("span", { class: `dot ${watcher ? "online" : "offline"}` }), watcher ? "Watcher running" : "Watcher stopped"));
  const o = store.data;
  if (o) {
    const ok = o.herdr.ok;
    out.push(h("span", { title: ok ? "" : (o.herdr.error || "") }, h("span", { class: `dot ${ok ? "online" : "offline"}` }),
      ok ? "Herdr connected" : "Herdr unreachable"));
  }
  return inMenu ? (out.length ? h("div", { class: "health" }, out) : null) : out;
}

function countCell(n, label, cls) {
  return h("span", { class: `project-count${n ? (cls ? " " + cls : "") : " zero"}` }, h("span", { class: "sr" }, `${label} `),
    n ? String(n) : [h("span", { "aria-hidden": "true" }, "–"), h("span", { class: "sr" }, "none")]);
}

function projectRow(p, selected) {
  const idle = p.coordinator === "not running";
  const quiet = !p.needs && !p.running && !p.ready;
  const cls = p.needs ? "waiting" : p.running ? "running" : p.ready ? "ready" : idle ? "idle" : "";
  const a = h("a", { class: `item ${cls}`, "data-key": p.name, href: `#/p/${enc(p.name)}`, "aria-current": p.name === selected ? "page" : null },
    h("span", { class: "project-name" }, p.name));
  if (idle && quiet) a.append(h("span", { class: "meta" }, "Idle"));
  else a.append(countCell(p.needs, "Needs you", "wait"), countCell(p.running, "Running"), countCell(p.ready, "Ready for review", "pass"));
  a.title = idle ? `${p.name}: coordinator not running` : `${p.name}: coordinator ${p.coordinator}`;
  return a;
}

// Rows for the compact project switchers: needs first, then a ready count.
export function switchRows(selected) {
  const rows = [h("div", { class: "label" }, "Switch project")];
  for (const p of (store.data && store.data.projects) || []) {
    const idle = p.coordinator === "not running";
    const note = p.needs ? h("span", { class: "pending-count num" }, h("span", { class: "sr" }, "Needs you, "), String(p.needs))
      : p.ready ? h("span", { class: "meta" }, `${p.ready} ready`) : p.running ? h("span", { class: "meta" }, "Running")
        : idle ? h("span", { class: "meta" }, "Idle") : null;
    rows.push(h("a", { class: "item", href: `#/p/${enc(p.name)}`, "aria-current": p.name === selected ? "page" : null }, p.name, note));
  }
  return rows;
}

function draw() {
  const o = store.data;
  const total = totalNeeds(o);
  els.railNeeds.textContent = o ? String(total) : "–";
  els.mastNeeds.querySelector("strong").textContent = o ? String(total) : "–";
  drawHealth();
  if (o) {
    els.projTotal.textContent = String(o.projects.length);
    regions.projects.render(JSON.stringify([o.projects, nav.project]), () => o.projects.map((p) => projectRow(p, nav.project)));
  }
  const state = store.error ? [o ? "Counts may be out of date: " : "Projects unavailable: ", store.error, " ",
    h("button", { type: "button", class: "btn text", onclick: refreshOverview }, "Retry")]
    : o && !o.projects.length ? ["No projects yet."] : !o ? ["Loading projects…"] : [];
  regions.projState.render(JSON.stringify([store.error, !!o, o ? o.projects.length : 0]), () => state);
}
function drawHealth() {
  regions.health.render(JSON.stringify([watcher, store.data ? store.data.herdr : null]), () => healthNodes(false));
}

// What the rail and bar mark as current: the project, its view (overview / chat / ledger) and the page.
export function setNav(project, view, page) {
  nav = { project, view, page };
  const p = project || current.get();
  for (const [el, suffix, v] of [[els.linkOverview, "", "overview"], [els.linkChat, "/chat", "chat"], [els.linkLedger, "/ledger", "ledger"]]) {
    el.hidden = !p;
    if (p) el.href = `#/p/${enc(p)}${suffix}`;
    el.toggleAttribute("aria-current", page === "project" && view === v);
    if (page === "project" && view === v) el.setAttribute("aria-current", "page");
  }
  els.reposLink.toggleAttribute("aria-current", page === "repos");
  if (page === "repos") els.reposLink.setAttribute("aria-current", "page");
  els.newLink.toggleAttribute("aria-current", page === "new");
  if (page === "new") els.newLink.setAttribute("aria-current", "page");
  if (page !== "project") { setSession(null); setWatcher(undefined); }
  draw();
}

export function setWatcher(v) {
  watcher = v;
  drawHealth();
}

// The coordinator panel at the foot of the rail (project pages only).
export function setSession(c) {
  const s = els.session;
  s.hidden = !c;
  const [label, cls] = c ? coordLabel(c.status) : [];
  const model = c ? (c.model ? shortModelLine(c) : "Model unknown") : null;
  const pct = c ? c.context_pct : null;
  regions.session.render(JSON.stringify([label, cls, model, pct]), () => !c ? [] : [
    h("header", {}, h("h2", {}, "Coordinator"), h("span", { class: `status ${cls}` }, label)),
    h("p", {}, model),
    ...(pct !== null && pct !== undefined ? [
      h("div", { class: "row apart meta" }, h("span", {}, "Context used"), h("span", { class: "num" }, `${pct}%`)),
      h("div", { class: "context-bar", "aria-hidden": "true" }, h("span", { style: `width:${Math.max(0, Math.min(100, pct))}%` })),
    ] : [])]);
}

function shortModelLine(c) {
  const m = (c.model || "?").replace(/^claude-/, "").replace(/-(\d+)-(\d+)/, " $1.$2").replace(/^./, (x) => x.toUpperCase());
  return `${m} / ${c.effort || "?"}`;
}

// Coordinator status -> [label, status class]
export function coordLabel(s) {
  if (s === "working") return ["Working", "live"];
  if (s === "idle" || s === "done") return ["Idle", "pass"];
  if (s === "blocked") return ["At a dialog", "wait"];
  if (s === "not running") return ["Not running", ""];
  if (s === "unknown") return ["Unknown", ""];
  return [s || "Connecting", ""];
}
