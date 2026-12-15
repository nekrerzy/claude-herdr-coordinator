// Chat list bookkeeping, free of the DOM so it can be tested in Node: which items are new, where tool results
// belong, whether the view sticks to the bottom, and where to scroll after older messages are put on top.
"use strict";
(function (root) {
  const STICK_PX = 48; // "at the bottom" means within this many pixels of it

  class ChatLog {
    constructor() {
      this.ids = new Set();
      this.orphans = new Map(); // tool_use_id -> result item that arrived before its tool call (older page)
      this.start = null; // byte offset of the oldest loaded line; 0 = the transcript's beginning
      this.session = null;
    }

    reset(session, start) {
      this.ids.clear();
      this.orphans.clear();
      this.session = session;
      this.start = start;
    }

    // The items not seen before, in order. Results whose tool call is not loaded wait in `orphans`.
    fresh(items) {
      const out = [];
      for (const it of items) {
        if (!it || !it.id || this.ids.has(it.id)) continue;
        this.ids.add(it.id);
        out.push(it);
      }
      return out;
    }

    // A tool result to attach now (its chip exists) or later (returns false; kept until the chip appears).
    park(result, hasChip) {
      if (hasChip) return true;
      this.orphans.set(result.tool_use_id, result);
      return false;
    }

    claim(toolId) {
      const r = this.orphans.get(toolId);
      if (r) this.orphans.delete(toolId);
      return r || null;
    }

    hasOlder() {
      return typeof this.start === "number" && this.start > 0;
    }
  }

  function atBottom(scrollTop, scrollHeight, clientHeight, slack = STICK_PX) {
    return scrollHeight - scrollTop - clientHeight <= slack;
  }

  // After content is inserted above the view, keep the same message under the user's eyes.
  function anchoredTop(oldTop, oldHeight, newHeight) {
    return oldTop + (newHeight - oldHeight);
  }

  // Who a chat item belongs to. "you": a typed message; "coordinator": its replies and tool calls; "ran": a command
  // the user ran with `!`; "event": a separator (slash command, compaction, notification) that ends the turn;
  // null: an attachment (a tool result, a command's output) that joins the call it belongs to.
  function speakerOf(it) {
    switch (it && it.kind) {
      case "user": return "you";
      case "assistant": case "tool": return "coordinator";
      case "shell": return "ran";
      case "event": return "event";
      default: return null;
    }
  }

  // Split items into turns: consecutive items of one speaker share a turn (one header). `open` is the speaker of
  // the turn on screen that these items follow; a first turn of that speaker continues it (no new header).
  // Returns [{speaker, ts, items, continues}].
  function groupTurns(items, open = null) {
    const out = [];
    let cur = null;
    for (const it of items) {
      const who = speakerOf(it);
      if (who === null) { // attachments go with the turn they follow
        if (!cur) { cur = { speaker: open, ts: it.ts, items: [], continues: true }; out.push(cur); }
        cur.items.push(it);
        continue;
      }
      const prev = cur ? cur.speaker : open;
      if (who !== "event" && who === prev) {
        if (!cur) { cur = { speaker: who, ts: it.ts, items: [], continues: true }; out.push(cur); }
        cur.items.push(it);
        continue;
      }
      cur = { speaker: who, ts: it.ts, items: [it], continues: false };
      out.push(cur);
      if (who === "event") { cur = null; open = null; }
    }
    return out;
  }

  // A command's output for display: the first `max` lines, and whether there is more.
  function clipLines(text, max = 40) {
    const lines = String(text || "").split("\n");
    return { text: lines.slice(0, max).join("\n"), total: lines.length, more: lines.length > max };
  }

  // Whether to load an older page by itself: only while the log is on screen (attached and laid out), near its top
  // or not yet filled, and when there is an older page. A hidden chat never pages back through the transcript.
  function autoLoadOlder({ connected, clientHeight, scrollTop, scrollHeight, hasOlder, busy, failed }) {
    if (!connected || !(clientHeight > 0) || !hasOlder || busy || failed) return false;
    return scrollTop < 150 || scrollHeight <= clientHeight + 10;
  }

  const api = { ChatLog, atBottom, anchoredTop, STICK_PX, speakerOf, groupTurns, clipLines, autoLoadOlder };
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.CoordChat = api;
})(typeof window !== "undefined" ? window : globalThis);
