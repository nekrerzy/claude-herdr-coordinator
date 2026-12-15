// A stream ledger (coord's ledger.md) split into the parts the Ledger view shows, free of the DOM so it can be
// tested in Node: Next, State, Decisions and Facts (with their sources) and Log (newest first), then any other section.
"use strict";
(function (root) {
  const ORDER = ["next", "state", "decisions", "facts", "log"];

  // "## Name" sections in file order: [{key, title, text}]
  function sections(text) {
    const out = [];
    let cur = null;
    for (const line of String(text || "").split("\n")) {
      const m = /^##\s+(.+?)\s*$/.exec(line);
      if (m) { cur = { key: m[1].toLowerCase(), title: m[1], lines: [] }; out.push(cur); }
      else if (cur) cur.lines.push(line);
    }
    return out.map((s) => ({ key: s.key, title: s.title, text: s.lines.join("\n").trim() }));
  }

  // The "- " entries of a section (continuation lines joined), and the text that is not a list.
  function entries(text) {
    const items = [], rest = [];
    let cur = null;
    for (const line of String(text || "").split("\n")) {
      const m = /^\s{0,3}[-*]\s+(.*)$/.exec(line);
      if (m) { cur = [m[1]]; items.push(cur); }
      else if (cur && /^\s+\S/.test(line)) cur.push(line.trim());
      else { cur = null; if (line.trim()) rest.push(line); }
    }
    return { items: items.map((l) => l.join(" ")), rest: rest.join("\n").trim() };
  }

  // A fact's text and its source: "text (source: X, date)" -> {text, source: "X, date"}
  function fact(entry) {
    const m = /^(.*?)\s*\(source:\s*([^()]*)\)\s*$/i.exec(entry);
    return m ? { text: m[1], source: m[2].trim() } : { text: entry, source: null };
  }

  function parse(text) {
    const all = sections(text);
    const by = new Map(all.map((s) => [s.key, s]));
    const get = (k) => (by.get(k) || { text: "" }).text;
    const log = entries(get("log"));
    return {
      next: get("next"),
      state: get("state"),
      decisions: entries(get("decisions")).items.map(fact),
      facts: entries(get("facts")).items.map(fact),
      log: log.items.slice().reverse(), // newest first
      other: all.filter((s) => !ORDER.includes(s.key)),
    };
  }

  const api = { parse, sections, entries, fact };
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.CoordLedger = api;
})(typeof window !== "undefined" ? window : globalThis);
