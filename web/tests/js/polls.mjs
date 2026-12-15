// Poll-driven regions keep focus, scroll and overlay openers; the project views' composition; the chat's turns and
// `!` commands: node polls.mjs <chrome> <loginUrl> <profileDir>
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
  await region("ledger", "#/p/payments-api/ledger/export-migration", ".ledger-log > summary");
  await region("stream-picker", null, ".stream-picker a[aria-current]");
  await region("worker-rows", "#/p/payments-api/chat", ".worker-rows .worker-row:last-child");
  await region("queue-chat", null, ".queue-rows .queue-row");

  // a worker's drawer from the Coordinator view: kept current, and closing it returns focus to its row
  await ev(mark(".worker-rows .worker-row:first-child"));
  await ev(`() => { window.__t.el.click(); return 1; }`);
  await sleep(POLLS);
  results["drawer"] = await ev(`() => { const d = document.querySelector("dialog.drawer[open]");
    return { open: !!d, detail: !!(d && d.querySelector(".worker-detail .approval")), title: d && d.querySelector("h2").textContent }; }`);
  await ev(`() => { document.querySelector("dialog[open]").close(); return 1; }`);
  await sleep(100);
  results["opener-drawer"] = await ev(check);
  await go("#/p/payments-api");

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

  // 7. each view has one job: what it mounts, and the right column's panels
  const compose = `() => ({
    view: document.querySelector("main").dataset.view,
    chat: !!document.querySelector("main .panel.chat"), workers: !!document.querySelector("main #needs"),
    ledger: !!document.querySelector("main .ledger-view"),
    feed: [...document.querySelectorAll(".side-feed > .panel h2")].map((x) => x.textContent),
    switchProject: [...document.querySelectorAll("main button, main a")].some((b) => /switch project/i.test(b.textContent)),
  })`;
  for (const [name, hash] of [["overview", "#/p/payments-api"], ["coordinator", "#/p/payments-api/chat"], ["ledger", "#/p/payments-api/ledger"]]) {
    await go(hash);
    await until(`() => document.querySelector(".queue-rows .queue-row, .queue-rows .empty")`);
    results[`view-${name}`] = await ev(compose);
  }
  await go("#/p/payments-api/ledger/export-migration");
  await until(`() => document.querySelector(".ledger-part")`);
  results["ledger-parts"] = await ev(`() => ({
    parts: [...document.querySelectorAll(".ledger-panels > .ledger-part")].map((x) => x.dataset.key),
    firstLog: document.querySelector(".ledger-log li").textContent.trim(),
    logShown: document.querySelectorAll(".ledger-log li").length,
    older: (document.querySelector(".ledger-log .btn.text") || {}).textContent || null,
    sources: [...document.querySelectorAll(".ledger-part .source")].map((x) => x.textContent),
  })`);

  // 8. Needs you shows this project's items only; every project's items stay one click away
  for (const project of ["payments-api", "reporting"]) {
    await go(`#/p/${project}`);
    await until(`() => document.querySelector(".queue-rows .queue-row, .queue-rows .empty")`);
    results[`queue-${project}`] = await ev(`() => ({
      keys: [...document.querySelectorAll(".queue-rows .queue-row")].map((x) => x.dataset.key),
      num: document.querySelector(".queue .heading .num").textContent,
      all: document.querySelector(".queue footer .btn").textContent,
    })`);
  }

  // 8b. the Ledger view: a new stream updates in place (focus and right-column scroll kept); a slow answer for the
  // previous stream never shows under the new one; a failed load shows its error in place of the panels
  await send("Emulation.setDeviceMetricsOverride", { width: 1600, height: 700, deviceScaleFactor: 1, mobile: false }); // the right column scrolls
  await go("#/p/payments-api/ledger/reconciliation");
  await until(`() => document.querySelector(".ledger-part")`);
  await ev(`() => {
    const real = window.fetch.bind(window);
    window.__slow = "reconciliation"; window.__fail = null;
    window.fetch = (u, o) => {
      const url = String(u);
      if (window.__fail && url.includes("/stream/" + window.__fail)) return Promise.resolve(new Response(JSON.stringify({ error: "bad gateway" }), { status: 502, headers: { "Content-Type": "application/json" } }));
      if (window.__slow && url.includes("/stream/" + window.__slow)) return new Promise((r) => setTimeout(() => r(real(u, o)), 1500));
      return real(u, o);
    };
    const col = document.querySelector(".side-feed"); col.scrollTop = 60; window.__colScroll = col.scrollTop;
    window.__ledger = document.querySelector(".ledger-view");
    document.querySelector('.stream-picker a[data-key="export-migration"]').focus();
    return 1;
  }`);
  await key("Enter", 13, "\r");
  await until(`() => (document.querySelector(".ledger-part.next") || {}).textContent?.includes("retry cursor")`);
  results["stream-switch"] = await ev(`() => ({ focus: document.activeElement.dataset.key || document.activeElement.tagName,
    columnScroll: [window.__colScroll, document.querySelector(".side-feed").scrollTop], sameView: document.querySelector(".ledger-view") === window.__ledger })`);
  await ev(`() => { location.hash = "#/p/payments-api/ledger/reconciliation"; setTimeout(() => { location.hash = "#/p/payments-api/ledger/export-migration"; }, 100); return 1; }`);
  await sleep(2500); // the slow reconciliation answer has arrived by now
  results["stream-race"] = await ev(`() => ({ current: document.querySelector(".stream-picker [aria-current]").dataset.key,
    next: document.querySelector(".ledger-part.next").textContent })`);
  await ev(`() => { window.__slow = null; window.__fail = "reconciliation"; location.hash = "#/p/payments-api/ledger/reconciliation"; return 1; }`);
  await sleep(1200);
  results["stream-error"] = await ev(`() => ({ current: document.querySelector(".stream-picker [aria-current]").dataset.key,
    error: (document.querySelector(".ledger-panels .error") || {}).textContent || null,
    next: (document.querySelector(".ledger-part.next") || {}).textContent || null })`);
  await ev(`() => { window.__fail = "export-migration"; location.hash = "#/p/payments-api/ledger/export-migration"; return 1; }`);
  await sleep(1200);
  results["stream-error-kept"] = await ev(`() => ({ current: document.querySelector(".stream-picker [aria-current]").dataset.key,
    error: (document.querySelector(".ledger-panels .error") || {}).textContent || null,
    next: (document.querySelector(".ledger-part.next") || {}).textContent || null })`);

  await send("Emulation.setDeviceMetricsOverride", { width: 1600, height: 1000, deviceScaleFactor: 1, mobile: false });

  // 8c. where focus lands after overlays close: each flow presses its controls as a user would (focus, then click),
  // so every dialog has a real opener to hand focus back to
  const press = (sel, text) => ev(`() => {
    const el = [...document.querySelectorAll(${JSON.stringify(sel)})].find((x) => ${JSON.stringify(text || "")} === "" || x.textContent.trim() === ${JSON.stringify(text || "")});
    if (!el) return "missing";
    el.focus(); el.click(); return "ok";
  }`);
  const landed = () => ev(`() => { const a = document.activeElement;
    return { dialogs: document.querySelectorAll("dialog[open]").length, view: document.querySelector("main").dataset.view,
      focus: a.id || (a.classList.contains("clear") ? "discard-button" : a.tagName), draft: (document.querySelector(".composer textarea") || {}).value ?? null }; }`);
  const flows = {};
  // "Go to chat" in a running worker's drawer, on the Coordinator view
  await go("#/p/payments-api/chat");
  await until(`() => document.querySelector('.worker-rows [data-key="w:reconcile"]')`);
  await press('.worker-rows [data-key="w:reconcile"]');
  await until(`() => document.querySelector("dialog.drawer[open]")`);
  await press("dialog.drawer[open] footer .btn", "Go to chat");
  await sleep(400);
  flows["go-to-chat"] = await landed();
  // "Tell the coordinator" from a task opened in the workspace inbox: from the Overview, and already on that chat
  for (const [flow, hash] of [["tell-from-overview", "#/p/reporting"], ["tell-on-chat", "#/p/reporting/chat"]]) {
    await go(hash);
    await until(`() => document.querySelector(".queue-rows .queue-row")`);
    await press(".side .links .global");
    await until(`() => document.querySelector('dialog[open] [data-key="reporting|b|monthly-summary"]')`);
    await press('dialog[open] [data-key="reporting|b|monthly-summary"]');
    await until(`() => document.querySelectorAll("dialog[open]").length === 2`);
    await press("dialog[open] a.btn", "Tell the coordinator");
    await sleep(600);
    flows[flow] = await landed();
  }
  // Discard a draft: confirmed, focus goes back to the composer; kept, to the Discard button
  await go("#/p/payments-api/chat");
  await until(`() => document.querySelector(".composer textarea")`);
  for (const [flow, answer] of [["keep-draft", "Keep editing"], ["discard-draft", "Discard draft"]]) {
    await ev(`() => { const t = document.querySelector(".composer textarea"); t.focus(); t.value = "half a thought"; t.dispatchEvent(new Event("input")); return 1; }`);
    await press(".composer .clear");
    await until(`() => document.querySelector('dialog[open][role="alertdialog"]')`);
    await press('dialog[open][role="alertdialog"] .btn', answer);
    await sleep(400);
    flows[flow] = await landed();
  }
  results["focus-flows"] = flows;

  // 9. the chat: speaker turns, a "You ran" turn for a ! command, its output shown as text, no caveat text
  await go("#/p/payments-api/chat");
  await until(`() => document.querySelector(".turn.ran .shell details")`);
  results["turns"] = await ev(`() => ({
    speakers: [...document.querySelectorAll(".thread > .turn")].map((t) => t.dataset.speaker + ":" + t.querySelector(".turn-head b").textContent),
    headsWithTime: [...document.querySelectorAll(".thread > .turn")].every((t) => !!t.querySelector(".turn-head time")),
    toolsInCoordinator: [...document.querySelectorAll(".tool-row")].every((r) => r.closest(".turn.coordinator")),
    caveat: /caveat|DO NOT respond|bash-input|bash-stdout/i.test(document.querySelector(".thread").textContent),
  })`);
  // where each speaker sits: your turns on the right (at most 70%), the coordinator's on the left at full width;
  // below 720 px both are full width
  const sides = () => ev(`() => {
    const th = document.querySelector(".thread").getBoundingClientRect();
    return [...document.querySelectorAll(".thread > .turn")].map((t) => {
      const r = t.getBoundingClientRect(), b = t.querySelector(".turn-head").lastElementChild.getBoundingClientRect(); // the header ends at the right
      const p = t.querySelector(".turn-body p, .turn-body .cmd");
      return { speaker: t.dataset.speaker, left: Math.round(r.left - th.left), right: Math.round(th.right - r.right),
        share: Math.round(100 * r.width / th.width), headRight: Math.round(r.right - b.right) < 24,
        textAlign: p ? getComputedStyle(p).textAlign : null };
    });
  }`);
  results["sides-1600"] = await sides();
  await send("Emulation.setDeviceMetricsOverride", { width: 700, height: 1000, deviceScaleFactor: 1, mobile: false });
  await sleep(300);
  results["sides-700"] = await sides();
  await send("Emulation.setDeviceMetricsOverride", { width: 1600, height: 1000, deviceScaleFactor: 1, mobile: false });
  await sleep(300);
  results["shell"] = await ev(`() => {
    const sh = document.querySelector(".turn.ran .shell");
    const out = sh.querySelector("details.shell-out:not(.err)");
    const closed = !out.open;
    out.querySelector("summary").click();
    const pre = out.querySelector("pre");
    const shown = pre.textContent.split("\\n").length;
    const more = out.querySelector(".btn.text");
    const label = more && more.textContent;
    if (more) more.click();
    return { cmd: sh.querySelector(".cmd").textContent, closed, shown, label, all: pre.textContent.split("\\n").length,
      literal: pre.textContent.includes("<script>window.__pwned=1</script>") && pre.textContent.includes("<b>not bold</b>"),
      elements: sh.querySelectorAll("script, b").length, ran: window.__pwned === 1,
      errors: (sh.querySelector("details.shell-out.err pre") || {}).textContent };
  }`);
} catch (e) {
  results.error = String(e && e.stack || e);
}
console.log(JSON.stringify({ results, logs }));
done(0);
