// Coord Board: coord's workers as a kanban in Herdr. One mod draws every part; the layout says which with
// props().part: "top" (the pinned Board tab with its needs-you badge, then the shown space's tabs), "board" (today's
// numbers, the next move, stream chips and four columns: NEEDS YOU, WORKING, READY TO LAND, DONE), "bottom" (counts,
// when coord was last read, any coord error) and "peek" (a worker's screen or a task's result, beside the board).
// Data comes from coord, read-only: snapshot.py beside this file runs `coord status --json --no-sync` and
// `coord todo list --json` and reads coord's registry.json and tasks/*/status.json, and prints the cards with their
// column. The board never runs a mutating coord command: no merge, push, set, close or cleanup. Its buttons show a
// worker's screen (`coord peek`), copy a hand-off command (never run it), and open result.md or a task's links.
// coord's workers run in the Herdr TUI (`herdr`, panes like wP:p2C), not in herdr-core, so this app can't focus their
// terminals: "Go to agent" shows `coord peek <task>` in the "peek" block instead.
// local.json beside this file may say {"coord": "/path/to/coord", "home": "/a/coord/home", "python": "python3"}.
import { View, div, image, svg } from "gpui-kit";
import { v_flex, h_flex, TextView } from "gpui-base";
import { spaces, run, props, exec, readTextFile, appHome, home, watchFolder, shared, setShared, window, knownAgents, nextCommand, layout, checking } from "herdr";

const findNode = (node, id) => node?.id === id ? node : (node?.children ?? []).reduce((f, c) => f ?? findNode(c, id), null);

const MOD = "coord-board";
const C = {
  top: "#101012", side: "#0f0f11", main: "#121214", card: "#1a1a1d", raised: "#242328", hover: "#1f1f23",
  line: "#1e1e20", line2: "#2a2a30", text: "#e4e4e7", soft: "#c8c8cc", muted: "#8a898e", dim: "#56555b",
  accent: "#b4a0db", accentDim: "#625187",
  you: "#ffb406", youBg: "#1f1a10", youCard: "#1b1912", youAsk: "#241f12", youLine: "#4a3a12",
  work: "#8f7fd1", land: "#53cf91", landBg: "#12201a", landLine: "#1d3a2c", done: "#6fb3f2", red: "#e0707f",
};
const COLS = [
  ["needs", "NEEDS YOU", C.you],
  ["working", "WORKING", C.work],
  ["ready", "READY TO LAND", C.land],
  ["done", "DONE", C.done],
];
const CHIPS = [
  ["#e0707f", "#3b1d24"], ["#3ec9b4", "#11302d"], ["#f0a050", "#3a2410"], ["#a690e8", "#2a2245"],
  ["#e6c35c", "#352c10"], ["#6fb3f2", "#152a40"], ["#e88cc8", "#3a1a30"], ["#8fd18a", "#1c321c"],
];
const MONO = "JetBrains Mono";
const SANS = "JetBrains Mono"; // Geist isn't installed here
const SAFETY_MS = 15000; // a read nothing asked for
const POLL_MS = 2000; // mtime check when the coord home is too big to watch
const ASK_MS = 5000; // how often the questions of workers at a dialog are read off their screens
const PEEK_MS = 3000; // how often an open worker screen is read again
// what coord writes when a task, a report, a hand-off or a worker's live status changes
const WATCHED = /\/(registry\.json|todo\.jsonl|inbox\.jsonl|events\.jsonl|tasks\/[^/]+\/status\.json)$/;
const KEYS = ["registry.json", "todo.jsonl", "inbox.jsonl", "events.jsonl"];
const MARK = {
  dialog: ["at a dialog", C.you], blocked: ["blocked", C.you], failed: ["✗ failed", C.red], todo: ["hand-off", C.you],
  gone: ["✗ worker gone, no final report", C.red], stopped: ["? stopped without a final report", C.you],
  unknown: ["? live state unknown", C.muted], validated: ["validated, worker not closed", C.land],
  cancelled: ["cancelled", C.dim],
};

const VIEW = "coord-board.view"; // shared: "board" or "work", which child of the main stack shows
const LEFT = "coord-board.left"; // shared: when the top bar last sent a picked space to the work view (ms)
const FOCUS = "coord-board.focus"; // shared: Focus is on (the top bar fades tabs too)
const COUNTS = "coord-board.counts"; // shared: what the top bar and status bar count
const PEEK = "coord-board.peek"; // shared: what the peek block shows {key, mode: "screen"|"file", path?, pane?, worker?}

const firstLine = (s) => ((s ?? "").split("\n").map((l) => l.trim()).find(Boolean) ?? "").slice(0, 200);
const mono = (size, color, text) => div().font_family(MONO).text_size(size).text_color(color).child(text);
const icon = (name, size, color) => svg(`mods/${MOD}/${name}.svg`).size(size).flex_none().text_color(color);
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const hhmm = (ms) => new Date(ms).toTimeString().slice(0, 5);
const base = (p) => String(p).split("/").filter(Boolean).pop() ?? String(p);
const chipColor = (name) => CHIPS[[...String(name ?? "")].reduce((h, ch) => (h * 31 + ch.charCodeAt(0)) >>> 0, 0) % CHIPS.length];

// a worker pane that may still be there to read: not closed by coord, not gone from Herdr
const hasScreen = (t) => t?.kind === "task" && !!t.pane && t.worker_status !== "closed" && !["gone", "replaced"].includes(t.live);

function dur(ms) {
  const m = Math.max(0, Math.floor(ms / 60000));
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  return h < 24 ? `${h}h ${String(m % 60).padStart(2, "0")}m` : `${Math.floor(h / 24)}d`;
}
function chip(name) {
  const [fg, bg] = chipColor(name);
  return div().flex_none().px(5).rounded(3).bg(bg).text_color(fg).font_family(SANS).text_size(11).child(name);
}

// local.json beside the installed mod: which coord, which home, which python
async function loadConfig() {
  let cfg = {};
  try { cfg = JSON.parse((await readTextFile(`${appHome()}/mods/${MOD}/local.json`)) || "{}"); } catch { /* defaults */ }
  const str = (v) => (typeof v === "string" && v.trim() ? v.trim() : null);
  let dir = str(cfg.home);
  if (!dir) {
    try { dir = (await exec("sh", ["-c", 'printf %s "$COORD_HOME"'])).stdout.trim(); } catch { /* the default */ }
  }
  return { coord: str(cfg.coord) ?? "coord", python: str(cfg.python) ?? "python3", home: dir || `${home()}/.local/share/coord` };
}

// what a worker at a dialog asks: the lowest line on its screen that ends a question (as Slate reads it)
function question(screen) {
  const lines = String(screen ?? "").split("\n").map((l) => l.replace(/^[\s│┃╭╰╮╯─━❯›>⎿⏺●•◆□☐✳*]+/u, "").trim()).reverse();
  const q = lines.find((l) => l.length >= 10 && /\p{L}/u.test(l) && /\?(\s|\)|$)/.test(l) && !l.startsWith("?") && !/shortcuts/i.test(l));
  return !q ? "" : q.length > 160 ? q.slice(0, 159) + "…" : q;
}

// what a needs-you card asks for, in one line
function asks(t, screenQ) {
  if (t.mark === "dialog") return screenQ || "Waiting at an approval or trust dialog: open its screen";
  if (t.mark === "blocked") return t.headline || "Blocked: needs a decision";
  if (t.mark === "failed") return t.headline || "Failed: relaunch, escalate or cancel";
  const td = t.todos?.[0];
  return td ? `#${td.id} ${td.text}` : (t.needs_user?.[0] ?? t.headline ?? t.title);
}

export default class CoordBoard extends View {
  init(_props, cx) {
    this.part = _props?.part ?? props()?.part ?? "board";
    this.now = Date.now();
    if (this.part === "top" || this.part === "bottom") { // the bars only draw what the board shares, and the clock
      cx.timer.every(30000, (cx) => { this.now = Date.now(); cx.notify(); });
      return;
    }
    if (this.part === "peek") return this.initPeek(cx);
    this.h = cx.focus_handle();
    this.cards = [];
    this.week = [0, 0, 0, 0, 0, 0, 0];
    this.counts = {};
    this.problem = null;
    this.polling = false;
    this.again = false;
    this.lastRead = 0;
    this.readAt = 0;
    this.sig = null;
    this.watchMode = "starting";
    this.asks = {}; // task key -> the question on its screen
    this.asking = false;
    this.claude = null; // Herdr's program entry for claude, for the card icon
    this.filter = null; // a stream, or null for all
    this.sel = null; // the selected card key
    this.focus = false;
    this.copied = null; // the todo id or card key just copied
    if (checking()) return; // herdr-app check: draw the empty board, run nothing
    // Focus starts off; the layout remembers shown blocks across reloads, so close them to match
    run("layout.hide", { id: "focus-term" });
    run("layout.hide", { id: "peek" });
    if (shared(FOCUS)) setShared(FOCUS, false);
    cx.spawn(async (cx) => {
      this.cfg = await loadConfig();
      this.watch(cx);
      this.refresh(cx);
      try { this.claude = (await knownAgents()).find((p) => p.key === "claude" || /claude/i.test(p.name ?? "")) ?? null; } catch { /* letters */ }
      cx.notify();
    });
    // coord-board.<command> from keys.json or `herdr-app do`: works while the board doesn't have the keyboard
    cx.spawn(async (cx) => { for (;;) { this.command(String(await nextCommand()).replace(/^coord-board\./, ""), cx); cx.notify(); } });
    cx.timer.every(1000, (cx) => this.tick(cx));
    cx.timer.every(ASK_MS, (cx) => this.readAsks(cx));
    cx.timer.every(30000, (cx) => { this.now = Date.now(); cx.notify(); });
  }

  // ---- data -------------------------------------------------------------------------------------------------

  // reads again whenever coord writes its registry, a report, a todo or an inbox/event line. The coord home holds
  // every task's tmp folder (far over watchFolder's 4096-directory limit), so a rejected watch falls back to
  // checking the four top-level files' mtimes and sizes every 2s, as `coord board` does.
  watch(cx) {
    const dir = this.cfg.home;
    cx.spawn(async (cx) => {
      for (;;) {
        let paths;
        try { paths = await watchFolder(dir); } catch { this.watchMode = "poll"; cx.notify(); return; }
        this.watchMode = "watch";
        if (paths.some((p) => p === dir || WATCHED.test(p))) this.refresh(cx);
      }
    });
  }

  tick(cx) {
    if (!this.cfg) return;
    if (this.watchMode === "poll" && Date.now() - (this.polled ?? 0) >= POLL_MS && !this.statting) {
      this.polled = Date.now();
      this.statting = true;
      cx.spawn(async (cx) => {
        try {
          const r = await exec("stat", ["-c", "%n %Y %s", ...KEYS.map((k) => `${this.cfg.home}/${k}`)], { timeout: 5000 });
          const sig = r.stdout.trim();
          if (this.sig !== null && sig !== this.sig) this.refresh(cx);
          this.sig = sig;
        } catch { /* the safety read covers it */ }
        this.statting = false;
      });
    }
    if (!this.polling && Date.now() - this.lastRead >= SAFETY_MS) this.refresh(cx);
  }

  refresh(cx) {
    if (!this.cfg) return;
    if (this.polling) { this.again = true; return; }
    this.polling = true;
    this.again = false;
    cx.spawn(async (cx) => {
      try {
        const r = await exec(this.cfg.python, [`${appHome()}/mods/${MOD}/snapshot.py`, "--coord", this.cfg.coord, "--home", this.cfg.home], { timeout: 60000 });
        if (r.code !== 0) throw new Error(firstLine((r.stderr ?? "").split("\n").filter(Boolean).pop()) || `snapshot exited ${r.code}`);
        const snap = JSON.parse(r.stdout);
        this.cards = snap.cards ?? [];
        this.counts = snap.counts ?? {};
        this.week = snap.validated_week ?? this.week;
        this.problem = snap.error || null;
        this.readAt = Date.now();
        if (this.sel && !this.cards.some((t) => t.key === this.sel)) this.sel = null;
      } catch (e) {
        this.problem = String(e.message ?? e);
      } finally {
        this.polling = false;
        this.lastRead = Date.now();
        this.now = Date.now();
      }
      this.share();
      cx.notify();
      this.readAsks(cx);
      if (this.again) this.refresh(cx);
    });
  }

  // what the bars draw; written only when it changed
  share() {
    const n = (k) => this.cards.filter((t) => t.column === k).length;
    const counts = { tasks: this.counts.tasks ?? 0, needs: n("needs"), working: n("working"), ready: n("ready"), done: n("done"),
      todos: this.counts.todos ?? 0, when: this.readAt ? hhmm(this.readAt) : null, problem: this.problem, mode: this.watchMode };
    if (JSON.stringify(counts) !== JSON.stringify(shared(COUNTS) ?? {})) setShared(COUNTS, counts);
  }

  readAsks(cx) {
    if (this.asking || !this.cfg) return;
    const at = this.cards.filter((t) => t.mark === "dialog" && t.kind === "task");
    if (!at.length) return;
    this.asking = true;
    cx.spawn(async (cx) => {
      let changed = false;
      for (const t of at) {
        let q = "";
        try {
          const r = await exec(this.cfg.coord, ["peek", t.key, "--lines", "40"], { timeout: 15000 });
          if (r.code === 0) q = question(r.stdout);
        } catch { /* no screen */ }
        if (q !== (this.asks[t.key] ?? "")) { this.asks[t.key] = q; changed = true; }
      }
      this.asking = false;
      if (changed) cx.notify();
    });
  }

  // ---- moving around ------------------------------------------------------------------------------------------

  visible() {
    const shown = this.cards.filter((t) => !this.filter || t.stream === this.filter);
    return COLS.flatMap(([k]) => shown.filter((t) => t.column === k && (!this.focus || k === "needs")));
  }

  pick(cx, key) {
    this.sel = key;
    const t = this.cards.find((x) => x.key === key);
    if (this.focus && t?.column === "needs") this.show(t, "screen");
    cx.notify();
  }

  move(cx, by) {
    const list = this.visible();
    if (!list.length) return;
    const i = list.findIndex((t) => t.key === this.sel);
    this.pick(cx, list[Math.max(0, Math.min(list.length - 1, i < 0 ? 0 : i + by))].key);
  }

  // the peek block beside the board: the worker's screen (coord peek), or a file (result.md, a linked file)
  show(t, mode, path) {
    if (!t) return;
    if (mode === "screen" && !hasScreen(t)) return;
    const file = mode === "file" ? (path ?? t.result) : null;
    if (mode === "file" && !file) return;
    setShared(PEEK, { key: t.key, mode, path: file, pane: t.pane, worker: t.worker, stream: t.stream, at: Date.now() });
    run("layout.show", { id: "peek" });
  }

  hidePeek() {
    run("layout.hide", { id: "peek" });
  }

  copy(cx, text, id) {
    if (!text) return;
    cx.write_to_clipboard(text);
    this.copied = id;
    cx.notify();
  }

  setFocus(cx, on, task) {
    this.focus = on;
    if (on) {
      const needs = this.visible();
      const t = task ?? needs.find((x) => x.key === this.sel) ?? needs[0];
      if (t) {
        this.sel = t.key;
        if (t.kind === "task") this.show(t, "screen");
      }
    } else {
      this.hidePeek();
      this.h?.focus();
    }
    setShared(FOCUS, on);
    cx.notify();
  }

  command(c, cx) {
    const t = this.cards.find((x) => x.key === this.sel);
    if (c === "focus") this.setFocus(cx, !this.focus);
    else if (c === "unfocus") { if (this.focus) this.setFocus(cx, false); }
    else if (c === "next") this.move(cx, 1);
    else if (c === "prev") this.move(cx, -1);
    else if (c === "go" && t) this.show(t, "screen");
    else if (c === "result" && t) this.show(t, "file");
    else if (c === "copy" && t?.todos?.[0]) this.copy(cx, t.todos[0].cmd || t.todos[0].text, t.todos[0].id);
    else if (c === "close") this.hidePeek();
    else if (c === "refresh") this.refresh(cx);
  }

  key(e, cx) {
    const k = e.key;
    const t = this.cards.find((x) => x.key === this.sel);
    if (k === "j" || k === "down") this.move(cx, 1);
    else if (k === "k" || k === "up") this.move(cx, -1);
    else if (k === "enter" && t) this.show(t, "screen");
    else if (k === "o" && t) this.show(t, "file");
    else if (k === "c" && t?.todos?.[0]) this.copy(cx, t.todos[0].cmd || t.todos[0].text, t.todos[0].id);
    else if (k === "f") this.setFocus(cx, !this.focus);
    else if (k === "escape" && this.focus) this.setFocus(cx, false);
    else if (k === "escape") this.hidePeek();
    else if (k === "r") this.refresh(cx);
    else return;
    cx.stop_propagation();
  }

  // ---- drawing ------------------------------------------------------------------------------------------------

  render() {
    if (this.part === "top") return this.top();
    if (this.part === "bottom") return this.bottom();
    if (this.part === "board") return this.board();
    if (this.part === "peek") return this.peek();
    return div().child(`coord-board: unknown part ${this.part}`);
  }

  glyph() {
    const p = this.claude;
    if (p?.icon) return p.tint ? svg(p.icon).size(14).flex_none().text_color(C.muted) : image(p.icon).w(14).h(14).flex_none();
    return div().w(14).h(14).flex_none().rounded(3).bg(C.raised).flex().items_center().justify_center()
      .font_family(MONO).text_size(9).text_color(C.muted).child("C");
  }

  btn(id, label, kind, onClick) {
    const [bg, fg, border] = kind === "you" ? [C.you, "#1a1300", C.you] : kind === "land" ? [C.land, "#08180f", C.land]
      : kind === "on" ? [C.you, "#1a1300", C.you] : [C.raised, C.text, C.line2];
    return div().id(id).flex_none().px(9).py(3).rounded(5).bg(bg).border(1).border_color(border).text_color(fg)
      .font_family(SANS).text_size(12).cursor_pointer().hover((st) => st.opacity(0.85))
      .on_click((_e, cx) => { cx.stop_propagation(); onClick(cx); }).child(label);
  }

  stat(label, value, color, extra, win) {
    return v_flex().flex_1().min_w(0).px(12).py(9).rounded(8).border(1)
      .bg(win ? C.landBg : C.card).border_color(win ? C.landLine : C.line)
      .child(mono(10, C.dim, label))
      .child(div().font_family(SANS).text_size(22).text_color(color).child(value))
      .children(extra ? [extra] : []);
  }

  // one open hand-off: its number and text, and Copy (the command if it has one, else the text). Never runs it.
  todoRow(t, td) {
    const what = td.cmd || td.text;
    const done = this.copied === td.id;
    return h_flex().w_full().gap(6).items_start()
      .child(mono(11, C.you, `#${td.id}`))
      .child(div().flex_1().min_w(0).font_family(SANS).text_size(12).text_color(C.soft).child(td.text))
      .child(this.btn(`copy-${t.key}-${td.id}`, done ? "Copied" : "Copy", "plain", (cx) => this.copy(cx, what, td.id)));
  }

  card(t) {
    const sel = t.key === this.sel, kindColor = COLS.find(([k]) => k === t.column)?.[2] ?? C.dim;
    const age = t.since ? dur(this.now - t.since * 1000) : null;
    const when = !age ? "" : t.column === "needs" ? `waiting ${age}` : t.column === "working" ? age
      : t.column === "ready" ? `ready ${age}` : `${t.mark} ${age} ago`;
    const facts = [];
    if (t.repos) facts.push([t.repos, C.muted]);
    if (t.model) facts.push([`${t.model} · ${t.effort}`, /≠|!/.test(`${t.model}${t.effort}`) ? C.red : C.muted]);
    if (t.ctx) facts.push([`ctx ${t.ctx}`, C.muted]);
    if (t.kind === "task" && t.live && t.live !== "unknown" && t.column !== "done") facts.push([`live ${t.live}`, t.live === "working" ? C.work : C.dim]);
    const mark = t.column !== "needs" && t.mark && t.mark !== "validated" && t.mark !== "cancelled" ? MARK[t.mark] : null;
    const todos = t.todos ?? [];
    const shownTodos = todos.slice(0, t.column === "needs" ? 3 : 2);

    const actions = h_flex().flex_wrap().gap(6)
      .when(hasScreen(t), (el) => el.child(this.btn(`go-${t.key}`, "Go to agent", t.column === "needs" ? "you" : "plain", () => this.show(t, "screen"))))
      .when(!!t.result, (el) => el.child(this.btn(`res-${t.key}`, "result.md", "plain", () => this.show(t, "file"))))
      .children((t.links ?? []).filter((l) => l !== t.result).slice(0, 3).map((l, i) => this.btn(`link-${t.key}-${i}`, /^https?:\/\//.test(l) ? "Open link" : base(l), "plain",
        (cx) => (/^https?:\/\//.test(l) ? cx.open_url(l) : this.show(t, "file", l)))));

    // a flex row (stretching, unlike h_flex) so the colour bar on the left runs the card's full height
    return div().id(`card-${t.key}`).w_full().flex_none().flex().flex_row().rounded(6).overflow_hidden()
      .bg(t.column === "needs" ? C.youCard : C.card).border(1).border_color(sel ? C.accentDim : C.line)
      .cursor_pointer().hover((st) => st.bg(C.hover))
      .on_click((_e, cx) => this.pick(cx, t.key))
      .child(div().w(3).flex_none().bg(kindColor))
      .child(v_flex().flex_1().min_w(0).px(11).py(9).gap(4)
        .child(h_flex().w_full().gap(6).items_center()
          .when(t.kind === "task", (el) => el.child(this.glyph()))
          .child(chip(t.stream))
          .child(div().flex_1().min_w(0).truncate().font_family(MONO).text_size(11).text_color(C.dim).child(t.kind === "task" ? t.key : "hand-offs"))
          .child(mono(11, t.column === "needs" ? C.you : t.column === "ready" ? C.land : C.dim, when)))
        .child(div().font_family(SANS).text_size(13).text_color(C.text).child(t.title))
        .when(!!t.headline && t.column !== "needs", (el) => el.child(div().font_family(SANS).text_size(12).text_color(C.muted).child(t.headline)))
        .when(t.column === "needs", (el) => el.child(v_flex().px(8).py(6).gap(4).rounded(4).bg(C.youAsk)
          .child(mono(10, C.you, t.mark === "todo" ? "NEEDS YOU" : `ASKS YOU · ${MARK[t.mark]?.[0] ?? t.mark}`))
          .when(t.mark !== "todo", (e) => e.child(div().font_family(SANS).text_size(12).text_color(C.soft).child(asks(t, this.asks[t.key]))))
          .children(shownTodos.map((td) => this.todoRow(t, td)))
          .when(todos.length > shownTodos.length, (e) => e.child(mono(11, C.dim, `+${todos.length - shownTodos.length} more (coord todo list)`)))))
        .when(t.column !== "needs" && todos.length > 0, (el) => el.child(v_flex().px(8).py(6).gap(4).rounded(4).bg(C.youAsk)
          .child(mono(10, C.you, `AFTER REVIEW · ${plural(todos.length, "hand-off")}`))
          .children(shownTodos.map((td) => this.todoRow(t, td)))
          .when(todos.length > shownTodos.length, (e) => e.child(mono(11, C.dim, `+${todos.length - shownTodos.length} more`)))))
        .when(!!mark, (el) => el.child(mono(11, mark[1], `→ ${mark[0]}`)))
        .when(!!t.escalation, (el) => el.child(mono(11, C.accent, `↑ escalated to ${t.escalation.child} (${t.escalation.state})`)))
        .when(!!t.escalation_of, (el) => el.child(mono(11, C.accent, `↑ escalation of ${t.escalation_of}`)))
        .child(h_flex().flex_wrap().gap(10).children(facts.map(([s, c]) => mono(11, c, s))))
        .child(actions));
  }

  board() {
    // drawing means the stack shows the board (a hidden child doesn't draw, nor take commands): tell the top bar,
    // which can't see the stack, also after a keys.json layout.select brought the board back
    // (not right after the top bar sent a picked space to its terminal: the board can draw once more before the stack switches)
    if (shared(VIEW) === "work" && Date.now() - (shared(LEFT) ?? 0) > 1500) setShared(VIEW, "board");
    const shown = this.cards.filter((t) => !this.filter || t.stream === this.filter);
    const by = (k) => shown.filter((t) => t.column === k);
    const needs = by("needs");
    const week = this.week;
    const maxW = Math.max(1, ...week);
    const dimmed = (el) => el.when(this.focus, (e) => e.opacity(0.18));
    const next = needs[0]; // snapshot.py sorts NEEDS YOU: dialogs, blocked, failed, then hand-offs; oldest first
    const streams = [...new Set(this.cards.map((t) => t.stream))].sort();
    const all = (k) => this.cards.filter((t) => t.column === k).length;

    const strip = dimmed(div().w_full().flex_none().flex().flex_row().gap(10)
      .child(this.stat("VALIDATED TODAY", String(week[6]), C.land,
        h_flex().h(22).mt(4).gap(4).items_end().children(week.map((n, i) =>
          div().flex_1().h(Math.max(2, Math.round(20 * n / maxW))).rounded(2).bg(C.land).opacity(i === 6 ? 1 : 0.3))), true))
      .child(this.stat("NEEDS YOU", String(all("needs")), C.you))
      .child(this.stat("WORKING", String(all("working")), C.work))
      .child(this.stat("READY TO LAND", String(all("ready")), C.land))
      .child(this.stat("OPEN TODOS", String(this.counts.todos ?? 0), C.text, mono(10, C.dim, `${this.counts.live ?? 0} live workers`))));

    const nextTodo = next?.todos?.[0];
    const banner = next && h_flex().w_full().flex_none().gap(14).px(14).py(10).rounded(8).items_center()
      .bg(C.youBg).border(1).border_color(C.youLine)
      .child(mono(10, C.you, "NEXT MOVE"))
      .child(v_flex().flex_1().min_w(0)
        .child(div().font_family(SANS).text_size(15).text_color(C.text).truncate()
          .child(next.mark === "todo" ? `${next.kind === "task" ? next.key : `stream ${next.stream}`}: ${asks(next)}`
            : `${next.key} asks: “${asks(next, this.asks[next.key])}”`))
        .child(mono(11, C.muted, [next.stream, next.since ? `waiting ${dur(this.now - next.since * 1000)}` : null,
          next.todos?.length ? plural(next.todos.length, "hand-off") : null, MARK[next.mark]?.[0]].filter(Boolean).join(" · "))))
      .when(!!nextTodo, (el) => el.child(this.btn("next-copy", this.copied === nextTodo?.id ? "Copied" : "Copy", "you",
        (cx) => this.copy(cx, nextTodo.cmd || nextTodo.text, nextTodo.id))))
      .when(hasScreen(next), (el) => el.child(this.btn("next-focus", "Focus  ⏎", nextTodo ? "plain" : "you", (cx) => this.setFocus(cx, true, next))))
      .when(hasScreen(next), (el) => el.child(this.btn("next-go", "Go to agent", "plain", () => this.show(next, "screen"))));

    const chips = h_flex().w_full().flex_none().gap(6).items_center()
      .child(dimmed(h_flex().flex_1().min_w(0).flex_wrap().gap(6).items_center()
        .child(this.filterChip(null, "all", this.cards.length))
        .children(streams.map((p) => this.filterChip(p, p, this.cards.filter((t) => t.stream === p).length,
          this.cards.some((t) => t.stream === p && t.column === "needs"))))))
      .child(mono(11, C.dim, this.focus ? "click the board, then F to leave" : "j/k move · ⏎ agent · o result · c copy · r read"))
      .child(this.btn("focus", "◎ Focus  F", this.focus ? "on" : "plain", (cx) => this.setFocus(cx, !this.focus)));

    const column = ([k, label, color]) => {
      const list = by(k);
      const head = h_flex().w_full().h(22).flex_none().gap(7).items_center()
        .child(k === "needs" ? div().w(7).h(7).rounded(4).bg(color).loop("opacity", { from: 0.35, to: 1, period: 1200 })
          : k === "working" ? icon("spinner", 10, color).spin(900) : div().w(7).h(7).rounded(4).bg(color))
        .child(mono(11, C.dim, label))
        .child(div().px(5).rounded(8).bg(C.raised).font_family(MONO).text_size(10).text_color(C.muted).child(String(list.length)))
        .child(div().flex_1())
        .when(k === "done", (el) => el.child(mono(10, C.dim, "last hour")));
      const empty = { needs: "Nothing needs you.", working: "Nothing running.", ready: "Nothing to land.", done: "Nothing finished today." }[k];
      return v_flex().id(`col-${k}`).flex_1().min_w(0).min_h(0).gap(8)
        .when(this.focus && k !== "needs", (el) => el.opacity(0.18))
        .child(head)
        .child(v_flex().id(`list-${k}`).w_full().flex_1().min_h(0).gap(8).overflow_y_scrollbar()
          .children(list.map((t) => this.card(t)))
          .when(!list.length, (el) => el.child(div().py(16).w_full().flex().justify_center().font_family(SANS).text_size(12).text_color(C.dim)
            .child(this.readAt ? empty : "Reading coord…"))));
    };

    return v_flex().id("board").size_full().bg(C.main).px(16).pt(14).pb(10).gap(12)
      .track_focus(this.h).on_key_down((e, cx) => this.key(e, cx))
      .on_mouse_down("left", () => this.h.focus())
      .child(strip)
      .children(banner ? [banner] : [])
      .when(!!this.problem, (el) => el.child(mono(11, C.red, `coord: ${this.problem}`)))
      .child(chips)
      // a plain flex row: h_flex centres its children, which would shrink each column to its header
      .child(div().w_full().flex_1().min_h(0).flex().flex_row().gap(12)
        .children(COLS.map(column)));
  }

  filterChip(p, label, n, alert) {
    const on = this.filter === p;
    return h_flex().id(`chip-${label}`).flex_none().gap(6).px(8).py(2).rounded(5).items_center().cursor_pointer()
      .border(1).border_color(on ? C.accentDim : C.line2).bg(on ? "#1c1926" : "#00000000")
      .hover((st) => st.bg(C.hover))
      .on_click((_e, cx) => { this.filter = on ? null : p; cx.notify(); })
      .when(p !== null, (el) => el.child(div().w(7).h(7).rounded(4).bg(chipColor(p)[0])))
      .child(mono(11, on ? C.text : C.soft, label))
      .child(mono(11, C.dim, String(n)))
      .when(!!alert, (el) => el.child(div().w(6).h(6).rounded(3).bg(C.you)));
  }

  top() {
    const counts = shared(COUNTS) ?? {};
    const view = shared(VIEW) ?? "board";
    const focus = Boolean(shared(FOCUS));
    const space = spaces().find((s) => s.active);
    // a space picked in the sidebar or the picker shows its terminal, not the board (with the side terminal open,
    // the board stays and the side shows it)
    const side = findNode(layout(), "side");
    const sideOpen = Boolean(side && !side.hidden);
    if (space && this.lastSpace && space.id !== this.lastSpace && !focus && view === "board" && !sideOpen) {
      run("layout.select", { stack: "main", child: "work" });
      setShared(LEFT, Date.now());
      setShared(VIEW, "work");
    }
    this.lastSpace = space?.id;
    const mac = window()?.platform === "macos";
    const noDrag = (el) => el.on_mouse_down("left", (_e, cx) => cx.stop_propagation());
    const tabEl = (id, on, children, onClick, faded) => noDrag(h_flex().id(id).h_full().flex_none().px(11).items_center().gap(7).relative()
      .font_family(MONO).text_size(12).text_color(on ? C.text : C.muted).cursor_pointer()
      .hover((st) => st.text_color(C.text)).when(faded, (el) => el.opacity(0.25))
      .on_click(onClick)
      .children(children)
      .child(div().absolute().bottom(0).left(8).right(8).h(2).rounded(1).bg(on ? C.accent : "#00000000")));
    const boardTab = tabEl("tab-board", view === "board", [
      div().child("▦ Board"),
      ...(counts.needs ? [div().px(5).rounded(8).bg(C.you).text_color("#1a1300").text_size(10).font_weight(700).child(String(counts.needs))] : []),
    ], () => { run("layout.select", { stack: "main", child: "board" }); setShared(VIEW, "board"); }, false);
    const tabs = (space?.tabs ?? []).filter((t) => !t.settled || t.status === "blocked").map((t) =>
      tabEl(`tab-${t.id}`, view === "work" && t.active, [
        ...(t.status === "blocked" ? [div().w(7).h(7).rounded(4).bg(C.you)] : t.status === "working" ? [icon("spinner", 10, C.work).spin(900)] : []),
        div().child(t.name),
      ], () => { run("tab.select", { id: t.id }); run("layout.select", { stack: "main", child: "work" }); setShared(VIEW, "work"); },
      focus && t.status !== "blocked"));
    return h_flex().id("top").size_full().bg(C.top).border_b(1).border_color(C.line)
      .child(h_flex().w(mac ? 170 : 110).h_full().flex_none().pl(mac ? 84 : 16).items_center()
        .child(div().font_family(MONO).text_size(12).font_weight(700).text_color(C.accent).child("C O O R D")))
      .child(boardTab)
      .child(div().w(1).h(16).mx(4).bg(C.line2))
      .child(h_flex().id("tabs").flex_1().min_w(0).h_full().overflow_x_scrollbar().children(tabs))
      .child(h_flex().h_full().flex_none().pr(12).gap(6).items_center()
        .child(mono(11, C.muted, "commands"))
        .children((mac ? ["⌘", "⇧", "P"] : ["Ctrl", "Shift", "P"]).map((k) =>
          div().px(5).rounded(3).bg(C.raised).font_family(MONO).text_size(10).text_color(C.muted).child(k))));
  }

  bottom() {
    const c = shared(COUNTS) ?? {};
    const item = (text, color, dot) => h_flex().gap(5).items_center()
      .when(!!dot, (el) => el.child(div().w(6).h(6).rounded(3).bg(dot)))
      .child(mono(11, color, text));
    return h_flex().id("bottom").size_full().px(12).gap(16).items_center().bg(C.side).border_t(1).border_color(C.line)
      .child(item(plural(c.tasks ?? 0, "task"), C.muted))
      .child(item(`${c.working ?? 0} working`, C.muted, C.work))
      .child(item(`${c.needs ?? 0} ${c.needs === 1 ? "needs" : "need"} you`, c.needs ? C.you : C.muted, C.you))
      .child(item(`${c.ready ?? 0} ready`, C.muted, C.land))
      .child(item(`${c.done ?? 0} done`, C.muted, C.done))
      .child(item(plural(c.todos ?? 0, "open todo"), C.muted))
      .child(div().flex_1())
      .when(!!c.problem, (el) => el.child(div().min_w(0).truncate().child(item(`coord: ${String(c.problem).slice(0, 120)}`, C.red))))
      .child(item(c.when ? `coord read ${c.when}${c.mode === "poll" ? " · poll" : c.mode === "watch" ? " · watch" : ""}` : "reading coord…", C.dim))
      .child(item(hhmm(this.now), C.muted));
  }

  // ---- peek: a worker's screen or a task's file, read-only -------------------------------------------------------

  initPeek(cx) {
    this.text = "";
    this.err = null;
    this.loadedFor = null;
    this.loading = false;
    this.readAt = 0;
    if (checking()) return;
    cx.spawn(async (cx) => { this.cfg = await loadConfig(); cx.notify(); });
    // loads a new pick at once and reads an open screen again every PEEK_MS, only while the block shows (a hidden
    // block keeps its timers); a check with nothing new runs no program
    cx.timer.every(400, (cx) => {
      const p = shared(PEEK);
      if (!p || !this.peekShown()) return;
      if (this.loadedFor !== JSON.stringify(p)) this.loadPeek(cx, p, false);
      else if (p.mode === "screen" && Date.now() - this.readAt >= PEEK_MS) this.loadPeek(cx, p, true);
    });
  }

  peekShown() {
    const n = findNode(layout(), "peek");
    return Boolean(n && !n.hidden);
  }

  loadPeek(cx, p, again) {
    if (!this.cfg || this.loading) return;
    const id = JSON.stringify(p);
    if (!again && this.loadedFor === id) return;
    if (this.loadedFor !== id) { this.text = ""; this.err = null; }
    this.loadedFor = id;
    this.loading = true;
    cx.spawn(async (cx) => {
      try {
        if (p.mode === "screen") {
          const r = await exec(this.cfg.coord, ["peek", p.key, "--lines", "80"], { timeout: 15000 });
          if (r.code !== 0) throw new Error(firstLine((r.stderr ?? "").split("\n").filter(Boolean).pop()) || `coord peek exited ${r.code}`);
          this.text = r.stdout.replace(/\s+$/, "");
        } else {
          const s = await readTextFile(p.path);
          if (s === null) throw new Error(`${p.path} not found`);
          this.text = s;
        }
        this.err = null;
      } catch (e) {
        this.err = String(e.message ?? e);
      }
      this.loading = false;
      this.readAt = Date.now();
      cx.notify();
    });
  }

  peek() {
    const p = shared(PEEK);
    if (!p) return v_flex().size_full().bg(C.main).p(16).child(mono(12, C.dim, "Pick a card's Go to agent or result.md."));
    const tabBtn = (id, label, on, onClick) => div().id(id).flex_none().px(8).py(2).rounded(4).cursor_pointer()
      .bg(on ? C.raised : "#00000000").border(1).border_color(on ? C.line2 : "#00000000")
      .font_family(MONO).text_size(11).text_color(on ? C.text : C.muted).hover((st) => st.text_color(C.text))
      .on_click(onClick).child(label);
    const isTask = !String(p.key).startsWith("stream:");
    const head = h_flex().w_full().flex_none().h(34).px(12).gap(8).items_center().bg(C.top).border_b(1).border_color(C.line)
      .child(chip(p.stream ?? "-"))
      .child(div().flex_1().min_w(0).truncate().font_family(MONO).text_size(12).text_color(C.text).child(p.key))
      .when(isTask && !!p.pane, (el) => el.child(tabBtn("peek-screen", "Screen", p.mode === "screen", () => setShared(PEEK, { ...p, mode: "screen", path: null, at: Date.now() }))))
      .child(tabBtn("peek-file", p.mode === "file" && p.path ? base(p.path) : "result.md", p.mode === "file", () => setShared(PEEK, { ...p, mode: "file", path: p.mode === "file" ? p.path : `${this.cfg?.home ?? ""}/tasks/${p.key}/result.md`, at: Date.now() })))
      .child(tabBtn("peek-close", "×", false, () => run("layout.hide", { id: "peek" })));
    const note = p.mode === "screen"
      ? `coord peek ${p.key} · read-only, every ${PEEK_MS / 1000}s${this.readAt ? ` · ${hhmm(this.readAt)}` : ""}. The worker${p.worker ? ` ${p.worker}` : ""} runs in the Herdr TUI${p.pane ? ` (pane ${p.pane})` : ""}, not in this app: answer it there or through the coordinator.`
      : `${p.path} · read-only`;
    const md = !this.err && !!this.text && p.mode === "file" && /\.md$/i.test(p.path ?? "");
    const body = this.err ? mono(12, C.red, this.err)
      : !this.text ? mono(12, C.dim, "Reading…")
      : v_flex().w_full().children(this.text.split("\n").map((l) => div().font_family(MONO).text_size(11).text_color(C.soft).child(l || " ")));
    return v_flex().id("peek").size_full().bg(C.main).border_l(1).border_color(C.line)
      .child(head)
      .child(mono(10, C.dim, note).px(12).py(6).border_b(1).border_color(C.line))
      // markdown: a TextView scrolls itself and needs a definite box; other text: plain lines in a scroll area
      .child(md ? div().w_full().flex_1().min_h(0).px(12).py(8).font_family(SANS).text_size(13).text_color(C.text)
          .child(TextView.markdown(`peek-md-${p.key}-${p.path}`, this.text).selectable(true).scrollable(true).size_full())
        : v_flex().id("peek-body").w_full().flex_1().min_h(0).px(12).py(8).overflow_y_scrollbar().child(body));
  }
}
