// Node test of the ledger parser (static/ledgerdoc.js): run by test_frontend.py.
"use strict";
const assert = require("node:assert/strict");
const test = require("node:test");
const { parse } = require("../../coord_web/static/ledgerdoc.js");

const LEDGER = `# Ledger: web-ui

## Next

- Apply the feedback.

## State

v2 is under review.

## Decisions

- 2026-12-01 Keep v1 running. (source: user, 2026-12-01)
- 2026-12-02 Vendor the fonts
  and pin them.

## Facts

- The demo runs on port 24312 (source: web/tests/demo.py)
- No source here

## Log

- 2026-12-14 first
- 2026-12-15 second
- 2026-12-15 third

## Links

See the brief.
`;

test("parse() returns the sections in the Ledger view's order, facts with sources, the log newest first", () => {
  const d = parse(LEDGER);
  assert.equal(d.next, "- Apply the feedback.");
  assert.equal(d.state, "v2 is under review.");
  assert.deepEqual(d.decisions, [{ text: "2026-12-01 Keep v1 running.", source: "user, 2026-12-01" }, { text: "2026-12-02 Vendor the fonts and pin them.", source: null }]);
  assert.deepEqual(d.facts, [{ text: "The demo runs on port 24312", source: "web/tests/demo.py" }, { text: "No source here", source: null }]);
  assert.deepEqual(d.log, ["2026-12-15 third", "2026-12-15 second", "2026-12-14 first"]);
  assert.deepEqual(d.other, [{ key: "links", title: "Links", text: "See the brief." }]);
});

test("parse() of an empty or partial ledger", () => {
  assert.deepEqual(parse(""), { next: "", state: "", decisions: [], facts: [], log: [], other: [] });
  assert.deepEqual(parse("## Log\n\n- only").log, ["only"]);
});
