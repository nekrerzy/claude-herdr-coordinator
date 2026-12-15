// Poll-driven regions keep focus, scroll and overlay openers: node polls.mjs <chrome> <loginUrl> <profileDir>
// Drives headless Chromium over the DevTools protocol (Node's built-in WebSocket) on the demo server. The page's
// timers of 2.5 s or more run ten times faster, so "two polls" pass in about a second. Prints one JSON object:
// each check's measurements, plus console errors.
import { spawn } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";

const [, , chromeBin, login, profile] = process.argv;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(chromeBin, ["--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
  "--remote-debugging-port=0", `--user-data-dir=${profile}`, "--hide-scrollbars", "about:blank"], { stdio: "ignore" });
const done = (code) => { try { chrome.kill(); } catch { /* gone */ } process.exit(code); };
setTimeout(() => { console.log(JSON.stringify({ error: "timeout" })); done(1); }, 90_000);

let port = null;
for (let i = 0; i < 100 && !port; i++) {
  const f = `${profile}/DevToolsActivePort`;
  if (existsSync(f)) port = readFileSync(f, "utf8").split("\n")[0];
  else await sleep(100);
}
const target = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find((t) => t.type === "page");
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0;
const pending = new Map(), logs = [];
ws.addEventListener("message", (e) => {
  const m = JSON.parse(e.data);
  if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
  if (m.method === "Runtime.exceptionThrown") logs.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text);
  if (m.method === "Runtime.consoleAPICalled" && m.params.type === "error") logs.push(m.params.args.map((a) => a.value ?? a.description).join(" "));
});
const send = (method, params = {}) => new Promise((r) => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
const ev = async (fn) => {
  const r = await send("Runtime.evaluate", { expression: `(${fn})()`, awaitPromise: true, returnByValue: true });
  if (r.result.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description || r.result.exceptionDetails.text);
  return r.result.result.value;
};
const key = async (k, vk, text) => {
  for (const type of ["keyDown", "keyUp"]) await send("Input.dispatchKeyEvent", { type, key: k, code: k, windowsVirtualKeyCode: vk, ...(type === "keyDown" && text ? { text } : {}) });
};
const go = async (hash) => { await send("Page.navigate", { url: new URL(login).origin + "/" + hash }); await sleep(600); };
const until = async (fn, ms = 8000) => { for (const end = Date.now() + ms; Date.now() < end; await sleep(100)) if (await ev(fn)) return true; return false; };
const POLLS = 1400; // at least two polls of every region (5 s, 3 s timers scaled to 0.5 s, 0.3 s)

await send("Runtime.enable");
await send("Page.enable");
await send("Emulation.setDeviceMetricsOverride", { width: 1600, height: 1000, deviceScaleFactor: 1, mobile: false });
await send("Page.addScriptToEvaluateOnNewDocument", { source: `(() => {
  const st = window.setTimeout, si = window.setInterval, f = (ms) => (ms >= 2500 ? ms / 10 : ms);
  window.setTimeout = (fn, ms, ...a) => st(fn, f(ms), ...a);
  window.setInterval = (fn, ms, ...a) => si(fn, f(ms), ...a);
})();` });
await send("Page.navigate", { url: login });
await sleep(800);

// In the page: remember the focused element and the scroll of `scroller`, then report what changed.
const mark = (sel, scroller, top) => `() => {
  const el = document.querySelector(${JSON.stringify(sel)});
  if (!el) return "missing: " + ${JSON.stringify(sel)};
  el.focus();
  const sc = ${scroller ? `document.querySelector(${JSON.stringify(scroller)})` : "null"};
  if (sc) sc.scrollTop = ${top || 0};
  window.__t = { el, key: el.dataset.key || el.dataset.pane || el.value || el.textContent.trim(), sc, top: sc ? sc.scrollTop : null,
    menus: document.querySelectorAll("body > .menu").length };
  return "ok";
}`;
const check = () => {
  const t = window.__t, a = document.activeElement;
  return {
    sameNode: a === t.el,
    sameKey: !!a && a !== document.body && (a.dataset.key || a.dataset.pane || a.value || a.textContent.trim()) === t.key,
    scroll: t.sc ? [t.top, t.sc.scrollTop] : null,
    menus: [t.menus, document.querySelectorAll("body > .menu").length],
  };
};
const results = {};
async function region(name, hash, sel, scroller, top) {
  if (hash !== null) await go(hash);
  if (!(await until(`() => !!document.querySelector(${JSON.stringify(sel)})`))) { results[name] = { error: `not found: ${sel}` }; return; }
  const m = await ev(mark(sel, scroller, top));
  if (m !== "ok") { results[name] = { error: m }; return; }
  await sleep(POLLS);
  results[name] = await ev(check);
}

try {
  // 1. the rail's project list, the worker list, the detail (scrolled), the right column, the ledger
  await region("rail", "#/p/payments-api", '.project-list a[href="#/p/audit-log"]');
  await region("workers", null, ".task-set input:checked");
  await region("detail", null, "#worker-detail footer .btn.text", "#worker-detail .body", 40);
  await region("queue", null, ".queue-rows .queue-row");
  await region("events", null, ".event-list", ".event-list", 60);
  await region("ledger", null, ".stream summary");

  // 2. openers: a dialog opened from the detail and from the queue returns focus to its opener after polls
  for (const [name, sel] of [["opener-detail", "#worker-detail footer .btn.text"], ["opener-queue", ".queue-rows .queue-row"]]) {
    await ev(mark(sel));
    await ev(`() => { window.__t.el.click(); return 1; }`);
    await sleep(POLLS);
    await ev(`() => { document.querySelector("dialog[open]").close(); return 1; }`);
    await sleep(100);
    results[name] = await ev(check);
  }

  // 3. a menu stays open across polls and no closed menu is left in <body>
  await ev(`() => { document.querySelector("#worker-detail .heading .btn").click(); return 1; }`);
  await sleep(POLLS);
  results["menu-open"] = await ev(`() => ({ open: !!document.querySelector(".menu:popover-open"),
    triggerConnected: document.querySelector("#worker-detail .heading .btn").getAttribute("aria-expanded") === "true" })`);
  await key("Escape", 27);
  await sleep(200);
  results["menu-closed"] = await ev(`() => ({ menus: document.querySelectorAll("body > .menu").length })`);

  // 4. the Needs-you inbox and the Terminals dialog
  await ev(`() => { document.querySelector(".side .links .global").focus(); document.querySelector(".side .links .global").click(); return 1; }`);
  await region("inbox", null, "dialog[open] .inbox-group .item");
  await ev(`() => { document.querySelector("dialog[open]").close(); return 1; }`);
  await sleep(100);
  results["opener-inbox"] = await ev(`() => document.activeElement.classList.contains("global")`);
  await ev(`() => import("/static/overlays.js").then((m) => { m.openTerminals(); return 1; })`);
  await region("terminals-dialog", null, "dialog[open] .record[data-pane]:last-child", "dialog[open] .overlay-body", 80);
  await ev(`() => { document.querySelector("dialog[open]").close(); return 1; }`);

  // 5. the Terminals page
  await region("terminals-page", "#/terminals", ".records .record:last-child");

  // 6. the Repos filter: arrows move between the radios, Enter applies and closes
  await go("#/repos");
  await until(`() => [...document.querySelectorAll("button")].some((b) => b.textContent.startsWith("Filters"))`);
  await ev(`() => { const b = [...document.querySelectorAll("button")].find((b) => b.textContent.startsWith("Filters")); b.focus(); b.click(); return 1; }`);
  await sleep(150);
  await key("ArrowDown", 40);
  await sleep(150);
  results["filter-arrow"] = await ev(`() => ({ open: !!document.querySelector(".menu:popover-open"), focused: document.activeElement.value || null })`);
  await key("Enter", 13, "\r");
  await sleep(150);
  results["filter-enter"] = await ev(`() => ({ open: !!document.querySelector(".menu:popover-open"), focused: document.activeElement.textContent.trim() })`);
} catch (e) {
  results.error = String(e && e.stack || e);
}
console.log(JSON.stringify({ results, logs }));
done(0);
