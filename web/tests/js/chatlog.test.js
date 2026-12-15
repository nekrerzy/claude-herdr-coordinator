// Node test of the chat list bookkeeping (static/chatlog.js): run by test_frontend.py.
"use strict";
const assert = require("node:assert/strict");
const test = require("node:test");
const { ChatLog, atBottom, anchoredTop } = require("../../coord_web/static/chatlog.js");

test("fresh() passes each item once, in order, across polls and older pages", () => {
  const log = new ChatLog();
  log.reset("s", 500);
  assert.deepEqual(log.fresh([{ id: "a" }, { id: "b" }]).map((i) => i.id), ["a", "b"]);
  assert.deepEqual(log.fresh([{ id: "b" }, { id: "c" }]).map((i) => i.id), ["c"]); // a repeat after a reconnect
  assert.deepEqual(log.fresh([{ id: "z" }, { id: "a" }]).map((i) => i.id), ["z"]); // an older page
  assert.deepEqual(log.fresh([{}, null, { id: "" }]), []);
});

test("reset() forgets ids and records the session and window start", () => {
  const log = new ChatLog();
  log.reset("s1", 10);
  log.fresh([{ id: "a" }]);
  log.reset("s2", 0);
  assert.equal(log.session, "s2");
  assert.equal(log.hasOlder(), false);
  assert.equal(log.fresh([{ id: "a" }]).length, 1);
});

test("hasOlder() only while the window does not start at byte 0", () => {
  const log = new ChatLog();
  assert.equal(log.hasOlder(), false); // no reset yet
  log.reset("s", 1234);
  assert.equal(log.hasOlder(), true);
  log.start = 0;
  assert.equal(log.hasOlder(), false);
});

test("a result whose tool call is not loaded yet waits for it", () => {
  const log = new ChatLog();
  const r = { kind: "result", tool_use_id: "t1" };
  assert.equal(log.park(r, false), false);
  assert.equal(log.claim("t1"), r);
  assert.equal(log.claim("t1"), null);
  assert.equal(log.park(r, true), true);
});

test("atBottom(): within the slack counts as the bottom", () => {
  assert.equal(atBottom(900, 1500, 600), true); // exactly at the bottom
  assert.equal(atBottom(860, 1500, 600), true); // 40px above
  assert.equal(atBottom(800, 1500, 600), false); // 100px above: the user scrolled up
  assert.equal(atBottom(0, 300, 600), true); // content shorter than the view
});

test("anchoredTop(): content added above keeps the same message in view", () => {
  assert.equal(anchoredTop(40, 1000, 1600), 640);
  assert.equal(anchoredTop(0, 1000, 1000), 0);
});
