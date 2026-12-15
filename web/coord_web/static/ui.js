// Shared helpers: DOM building, icons, the API, timers tied to the current route, toasts, dialogs and menus.
// Server data only ever enters the page as text nodes / textContent (never innerHTML); Markdown goes through
// render.js, which sanitises it.
"use strict";

export const $ = (id) => document.getElementById(id);
export const enc = encodeURIComponent;

export function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "value") el.value = v;
    else if (k === "checked") el.checked = !!v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid instanceof Node ? kid : String(kid));
  }
  return el;
}

// Inline icons: fixed path data on a 24-unit grid (trusted constants; no server data goes into SVG).
const ICONS = {
  below: "M12 4v16m-6-6 6 6 6-6", up: "M12 20V4m-6 6 6-6 6 6", chat: "M4 4h16a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H9l-6 4V5a1 1 0 0 1 1-1ZM7 9h10M7 13h6",
  close: "m5 5 14 14M19 5 5 19", copy: "M9 8h12v13H9zM5 16H3V3h12v2", down: "m6 9 6 6 6-6",
  expand: "M14 4h6v6m0-6-7 7M4 14v6h6m-6 0 7-7", grid: "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
  inbox: "M2 13 5 4h14l3 9v7H2ZM2 13h6l1.5 3h5l1.5-3h6", ledger: "M4 4h16v16H4zM8 4v16M11.5 9H17m-5.5 4H15",
  left: "M20 12H4m6-6-6 6 6 6", list: "M3 5h18M3 12h18M3 19h18", moon: "M20.7 14a9 9 0 0 1-10.8-10.8A9 9 0 1 0 20.7 14Z",
  more: "M5 12h.3m6.55 0h.3m6.55 0h.3", plus: "M4 12h16M12 4v16", repo: "M5 19V5q0-2 2-2h12v18H7a2 2 0 1 1 0-4h12M9 7h5",
  right: "m9 6 6 6-6 6", sun: "M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5",
  swap: "m7 8 5-5 5 5m-10 8 5 5 5-5", terminal: "M2 4h20v16H2zM6 9l3 3-3 3m6 0h5", check: "m4 13 5 5L20 6",
  search: "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0Zm-2 5 6 6", filter: "M3 6h18M6 12h12m-9 6h6",
};
const SVG = "http://www.w3.org/2000/svg";
export function icon(name, cls) {
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("class", `ico ${name}${cls ? " " + cls : ""}`);
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(SVG, "path");
  path.setAttribute("d", ICONS[name]);
  svg.append(path);
  return svg;
}
export function brandMark() {
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("class", "mark");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("fill", "currentColor");
  const path = document.createElementNS(SVG, "path");
  path.setAttribute("d", "M1 7 7 1h16v5H8.8L6 8.8v6.4L8.8 18H23v5H7l-6-6zM10 10h11l-4 4h-7z");
  svg.append(path);
  return svg;
}

export async function api(path, body) {
  const opts = body === undefined ? {} : {
    method: "POST", body: JSON.stringify(body),
    headers: { "Content-Type": "application/json", "X-Coord-Web": "1" },
  };
  const r = await fetch(path, opts);
  const ctype = r.headers.get("Content-Type") || "";
  const data = ctype.startsWith("application/json") ? await r.json().catch(() => ({})) : await r.text();
  if (!r.ok) {
    const err = new Error((data && data.error) || `${r.status} ${r.statusText}`);
    err.status = r.status;
    throw err;
  }
  return data;
}

// ---------------------------------------------------------------- formatting
export function fmtDuration(s) {
  if (s === null || s === undefined) return null;
  const m = Math.floor(s / 60), hh = Math.floor(m / 60);
  return hh ? `${hh}h ${m % 60}m` : `${m}m`;
}
export const shortModel = (m) => (m || "").replace(/^claude-/, "").replace(/-(\d+)-(\d+)/, " $1.$2").replace(/^./, (c) => c.toUpperCase());
export function fmtTime(ts) {
  if (!ts) return null;
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return null;
  const sameDay = d.toDateString() === new Date().toDateString();
  return sameDay ? d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
    : d.toLocaleDateString([], { month: "short", day: "numeric" }) + " " + d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}
// "opus-5-5 ✓" -> {text: "Opus 5.5", verified: true}; "-" or empty -> null
export function modelOf(m) {
  if (!m || m === "-") return null;
  const verified = /✓/.test(m);
  return { text: shortModel(m.replace(/[✓✗?]/g, "").trim()), verified };
}
export function effortOf(e) {
  if (!e || e === "-") return null;
  return { text: e.replace(/[✓✗?]/g, "").trim(), verified: /✓/.test(e) };
}
export function pctOf(ctx) {
  const m = /(\d+(?:\.\d+)?)%/.exec(ctx || "");
  return m ? Math.max(0, Math.min(100, +m[1])) : null;
}

// ---------------------------------------------------------------- route lifetime
let cleanup = [];
export function onLeave(fn) { cleanup.push(fn); }
export function leaveRoute() {
  for (const fn of cleanup.splice(0)) { try { fn(); } catch (_) { /* closing */ } }
}
// Run fn now and every ms until the route changes; returns a function that runs it again at once.
export function every(ms, fn) {
  let stop = false, t = null, running = false;
  const tick = async () => {
    if (stop || running) return;
    clearTimeout(t);
    running = true;
    try { await fn(); } catch (e) { console.warn(e); }
    running = false;
    if (!stop) t = setTimeout(tick, ms);
  };
  tick();
  onLeave(() => { stop = true; clearTimeout(t); });
  return tick;
}

// ---------------------------------------------------------------- toast
let toastTimer = null;
export function toast(msg, err) {
  const t = $("toast");
  t.replaceChildren(h("span", {}, msg));
  t.className = "toast" + (err ? " error" : "");
  t.setAttribute("role", err ? "alert" : "status");
  if (err) t.append(h("button", { type: "button", class: "btn", onclick: () => hideToast() }, "Dismiss"));
  clearTimeout(toastTimer);
  try { if (t.matches(":popover-open")) t.hidePopover(); t.showPopover(); } catch (_) { /* no popover support */ }
  toastTimer = setTimeout(hideToast, err ? 8000 : 3500);
}
function hideToast() { try { $("toast").hidePopover(); } catch (_) { /* closed */ } }

// ---------------------------------------------------------------- poll-driven regions
// Every part of a page that a poll redraws goes through region(): it re-renders only when the data's signature
// changed, and then puts back keyboard focus (matched by a stable key), the scroll positions inside it, and the
// opener of an overlay that is still open (see openDialog). Values that tick on every poll (run times) stay out of
// the signature and are written into their text nodes in place.
const FOCUSABLE = "a[href],button,input,select,textarea,summary,[tabindex]:not([tabindex='-1'])";

// A key for a focusable element that survives a re-render: its row's data-key (and its place in that row), else
// what the control is and says.
export function focusKey(el, root) {
  const row = el.closest("[data-key]");
  if (row && root.contains(row)) {
    return row === el ? `k\u0000${row.dataset.key}` : `k\u0000${row.dataset.key}\u0000${[...row.querySelectorAll(FOCUSABLE)].indexOf(el)}`;
  }
  const label = el.getAttribute("aria-label") || (el.textContent || "").trim().slice(0, 80);
  return `t\u0000${el.tagName}\u0000${el.getAttribute("name") || ""}\u0000${el.getAttribute("value") || ""}\u0000${el.getAttribute("href") || ""}\u0000${label}`;
}
export function findByKey(root, key) {
  return [...root.querySelectorAll(FOCUSABLE)].find((e) => focusKey(e, root) === key) || null;
}
function scrollKey(el, root) {
  const sel = el.dataset.scroll ? `[data-scroll="${CSS.escape(el.dataset.scroll)}"]` : `${el.tagName.toLowerCase()}${[...el.classList].map((c) => "." + CSS.escape(c)).join("")}`;
  return [sel, [...root.querySelectorAll(sel)].indexOf(el)];
}

// Replace root's children, keeping focus and scroll. Nodes passed in again may be the same nodes (reused rows).
export function replaceKeeping(root, kids) {
  const active = document.activeElement;
  const key = active && active !== document.body && root.contains(active) ? focusKey(active, root) : null;
  const scrolls = [[null, root.scrollTop, root.scrollLeft]];
  for (const el of root.querySelectorAll("*")) if (el.scrollTop || el.scrollLeft) scrolls.push([scrollKey(el, root), el.scrollTop, el.scrollLeft]);
  root.replaceChildren(...[kids].flat(3).filter((k) => k !== null && k !== undefined && k !== false));
  const restore = () => {
    for (const [k, top, left] of scrolls) {
      const el = k ? root.querySelectorAll(k[0])[k[1]] : root;
      if (el) { el.scrollTop = top; el.scrollLeft = left; }
    }
  };
  restore();
  requestAnimationFrame(restore); // after any first-fill scrolling of the new nodes
  if (key && !root.contains(document.activeElement)) {
    const again = findByKey(root, key);
    if (again) again.focus({ preventScroll: true });
  }
}

// region(el, name): render(signature, build) redraws el only when the signature changed. The name marks the region
// so an overlay opened from inside it can find its opener again after a redraw.
export function region(el, name) {
  el.dataset.region = name;
  let sig;
  return {
    el,
    render(next, build) {
      if (next === sig) return false;
      sig = next;
      replaceKeeping(el, build());
      return true;
    },
    reset() { sig = undefined; },
  };
}

// ---------------------------------------------------------------- dialogs
// A modal <dialog>: the page is inert behind it, focus stays inside, Esc closes the top one, and focus returns to
// the control that opened it, unless whoever closes it names where focus goes next (close(after), closeAllDialogs(after):
// an element or a function returning one, or null for nowhere; applied once the close event has run).
// kind: "modal" | "modal wide" | "drawer" | "console".
export function openDialog({ kind = "modal", title, sub, label, role = "dialog", head, body, foot, tabs, onClose, closeLabel = "Close" }) {
  const active = document.activeElement;
  const fromMenu = active && active.closest ? active.closest(".menu") : null;
  const opener = fromMenu && fromMenu.trigger ? fromMenu.trigger : active;
  // If a poll redraws the opener's region while the overlay is open, focus returns to its replacement.
  const home = opener && opener.closest ? opener.closest("[data-region]") : null;
  const openerAt = home ? [home.dataset.region, focusKey(opener, home)] : null;
  const id = `dlg-${Math.random().toString(36).slice(2, 9)}`;
  const titleEl = h("h2", { id }, title);
  const close = h("button", { type: "button", class: "btn icon", "aria-label": closeLabel }, icon("close"));
  const headEl = h("header", { class: "overlay-head" },
    h("div", { class: "overlay-title" }, label ? h("span", { class: "meta" }, label) : null, titleEl, sub ? h("span", { class: "meta" + (sub.mono ? " mono" : "") }, sub.text || sub) : null),
    head || null, close);
  const bodyEl = h("div", { class: "overlay-body" }, body || []);
  const footEl = foot ? h("footer", { class: "overlay-foot" }, foot) : null;
  const dlg = h("dialog", { class: kind, role, "aria-labelledby": id }, headEl, tabs || null, bodyEl, footEl);
  let closed = false;
  const api_ = {
    el: dlg, body: bodyEl, head: headEl, foot: footEl, titleEl,
    close(after) { if (after !== undefined) dlg.focusAfter = after; if (!closed) dlg.close(); },
    setBody(...kids) { bodyEl.replaceChildren(...kids.flat(2).filter((k) => k !== null && k !== undefined && k !== false)); },
    setFoot(...kids) { if (footEl) footEl.replaceChildren(...kids.flat(2).filter((k) => k !== null && k !== undefined && k !== false)); },
  };
  close.addEventListener("click", () => api_.close());
  dlg.addEventListener("close", () => {
    closed = true;
    try { if (onClose) onClose(); } finally {
      dlg.remove();
      if (dlg.focusAfter !== undefined) { // the closer said where focus goes
        const to = typeof dlg.focusAfter === "function" ? dlg.focusAfter() : dlg.focusAfter;
        if (to && typeof to.focus === "function") to.focus();
        return;
      }
      let back = opener && opener.isConnected ? opener : null;
      if (!back && openerAt) {
        const r = document.querySelector(`[data-region="${CSS.escape(openerAt[0])}"]`);
        back = r && findByKey(r, openerAt[1]);
      }
      if (back && typeof back.focus === "function") back.focus();
    }
  });
  document.body.append(dlg);
  dlg.showModal();
  const auto = dlg.querySelector("[autofocus]");
  (auto || close).focus();
  return api_;
}
// Close every open dialog. `after` (see openDialog) replaces their focus return; with no dialog open it is applied now.
export function closeAllDialogs(after) {
  const open = [...document.querySelectorAll("dialog[open]")];
  if (!open.length && after) { const to = typeof after === "function" ? after() : after; if (to && to.focus) to.focus(); }
  for (const d of open) { if (after !== undefined) d.focusAfter = after; d.close(); }
}

// ---------------------------------------------------------------- menus
// A popover menu aligned with its trigger's edge, flipped to stay in the viewport; closes on selection, outside
// click or Esc. build() returns the rows (rebuilt on every open so they are current).
export function menu(trigger, build, { wide = false, label = "Menu", align = "end" } = {}) {
  // The popover exists only while it is open, so a redrawn trigger never leaves a box behind in <body>.
  trigger.setAttribute("aria-haspopup", "true");
  trigger.setAttribute("aria-expanded", "false");
  let box = null, closedAt = 0;
  function place() {
    const r = trigger.getBoundingClientRect();
    const w = box.offsetWidth, hgt = box.offsetHeight, vw = innerWidth, vh = innerHeight;
    if (vw <= 740) { box.style.left = `${Math.max(8, (vw - w) / 2)}px`; box.style.top = `${Math.max(8, (vh - hgt) / 2)}px`; return; }
    let left = align === "end" ? r.right - w : r.left;
    if (left + w > vw - 8) left = vw - 8 - w;
    if (left < 8) left = 8;
    let top = r.bottom + 4;
    if (top + hgt > vh - 8 && r.top - 4 - hgt >= 8) top = r.top - 4 - hgt;
    box.style.left = `${left}px`;
    box.style.top = `${Math.max(8, Math.min(top, vh - 8 - hgt))}px`;
  }
  const close = () => { if (box && box.matches(":popover-open")) box.hidePopover(); };
  trigger.addEventListener("click", () => {
    if (box) { close(); return; }
    if (performance.now() - closedAt < 250) return; // this click's pointerdown just light-dismissed it
    box = h("div", { class: "menu" + (wide ? " wide" : ""), popover: "auto", role: "group", "aria-label": label });
    box.trigger = trigger; // an overlay opened from an item returns focus here
    box.style.position = "fixed";
    box.style.inset = "auto";
    box.addEventListener("toggle", (e) => {
      if (e.newState !== "closed") return;
      trigger.setAttribute("aria-expanded", "false");
      const had = box.contains(document.activeElement);
      closedAt = performance.now();
      box.remove();
      box = null;
      if (had && trigger.isConnected) trigger.focus();
    });
    box.addEventListener("click", (e) => { if (e.target.closest("a,button:not([data-keep])")) close(); });
    box.replaceChildren(...build(close).flat().filter(Boolean));
    document.body.append(box);
    box.showPopover();
    trigger.setAttribute("aria-expanded", "true");
    place();
    const first = box.querySelector("[autofocus],input:checked,a,button:not(:disabled),input");
    if (first) first.focus();
  });
  onLeave(close);
  return { close };
}
