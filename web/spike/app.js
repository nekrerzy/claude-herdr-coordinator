// coord web spike: pane list, one live terminal, dialog keys, todos. Auth rides on the HttpOnly cookie.
"use strict";
const $ = (id) => document.getElementById(id);
const log = (m) => { $("log").textContent = `${new Date().toLocaleTimeString()} ${m}\n` + $("log").textContent; };
const term = new Terminal({ convertEol: false, scrollback: 2000, fontSize: 13 });
const fit = new FitAddon.FitAddon();
term.loadAddon(fit);
term.open($("term"));
fit.fit();
window.addEventListener("resize", () => fit.fit());

let pane = null, owned = false, es = null, frames = 0, lastFrameAt = 0;

async function api(path, body) {
  const opts = body === undefined ? {} : {
    method: "POST", body: JSON.stringify(body),
    headers: { "Content-Type": "application/json", "X-Coord-Web": "1" },
  };
  const r = await fetch(path, opts);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || r.status);
  return j;
}

async function loadPanes() {
  const { panes } = await api("/api/panes");
  const ul = $("panes");
  ul.replaceChildren();
  for (const p of panes) {
    const li = document.createElement("li");
    const c = p.coord ? ` [${p.coord.project || "-"} ${p.coord.role}${p.coord.task ? " " + p.coord.task : ""}]` : "";
    li.textContent = `${p.pane_id} ${p.agent || ""} ${p.agent_status || ""}${c}${p.owned ? " (input)" : " (read-only)"}`;
    li.className = (p.owned ? "own" : "ro") + (p.pane_id === pane ? " sel" : "");
    li.onclick = () => select(p.pane_id, p.owned);
    ul.append(li);
  }
}

function select(id, isOwned) {
  pane = id; owned = isOwned;
  $("title").textContent = `${id} ${isOwned ? "(input on)" : "(read-only)"}`;
  if (es) es.close();
  term.reset();
  frames = 0;
  const mode = $("mode").value;
  es = new EventSource(`/api/stream?pane=${encodeURIComponent(id)}&mode=${mode}&cols=${term.cols}&rows=${term.rows}`);
  es.addEventListener("frame", (e) => {  // poll mode: full visible screen as ANSI, repaint from home
    const f = JSON.parse(e.data);
    term.write("\x1b[H\x1b[2J" + f.text.replace(/\r?\n/g, "\r\n"));
    frames++;
    const now = performance.now();
    $("stat").textContent = `rev ${f.revision} read ${f.read_ms}ms gap ${Math.round(now - lastFrameAt)}ms frames ${frames} ${f.status || ""}`;
    lastFrameAt = now;
  });
  es.addEventListener("bytes", (e) => {  // observe mode: raw VT stream
    const b = Uint8Array.from(atob(JSON.parse(e.data).b64), (c) => c.charCodeAt(0));
    term.write(b);
    frames++;
    $("stat").textContent = `observe chunks ${frames}`;
  });
  es.addEventListener("end", (e) => log(`stream ended: ${e.data}`));
  es.onerror = () => log("stream error (see server log)");
  loadPanes();
}

term.onData(async (data) => {
  if (!pane || !owned) return;
  try { await api("/api/input", { pane, data }); } catch (e) { log(`input: ${e.message}`); }
});

document.querySelectorAll("[data-keys]").forEach((b) => b.onclick = async () => {
  if (!pane) return;
  const k = b.dataset.keys;
  const body = k.length === 1 ? { pane, data: k } : { pane, keys: [k] };
  try { const r = await api("/api/input", body); log(`sent ${JSON.stringify(r.sent)}`); } catch (e) { log(`keys: ${e.message}`); }
  term.focus();
});

$("newpane").onclick = async () => {
  try { const r = await api("/api/spike/pane", { label: "web-spike" }); log(`created ${r.pane} in ${r.cwd}`); select(r.pane, true); }
  catch (e) { log(`create: ${e.message}`); }
};
$("closepane").onclick = async () => {
  if (!pane || !owned) return log("only panes created here can be closed");
  try { const r = await api("/api/spike/close", { pane }); log(`closed ${r.closed}`); if (es) es.close(); pane = null; loadPanes(); }
  catch (e) { log(`close: ${e.message}`); }
};
$("refresh").onclick = () => loadPanes().catch((e) => log(e.message));
$("mode").onchange = () => pane && select(pane, owned);

async function loadTodos() {
  const { project, todos } = await api("/api/todos");
  $("project").textContent = project;
  const ul = $("todos");
  ul.replaceChildren();
  for (const t of todos) {
    const li = document.createElement("li");
    const btn = document.createElement("button");
    btn.textContent = "Done";
    btn.onclick = async () => {
      try { const r = await api("/api/todo/done", { n: t.id }); log(r.out); } catch (e) { log(`todo: ${e.message}`); }
      loadTodos();
    };
    li.append(btn, ` #${t.id} [${t.stream || "-"}] ${t.text}`);
    ul.append(li);
  }
}
$("reloadtodos").onclick = () => loadTodos().catch((e) => log(e.message));

loadPanes().catch((e) => log(e.message));
loadTodos().catch((e) => log(e.message));
