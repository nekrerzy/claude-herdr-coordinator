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

  const api = { ChatLog, atBottom, anchoredTop, STICK_PX };
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.CoordChat = api;
})(typeof window !== "undefined" ? window : globalThis);
