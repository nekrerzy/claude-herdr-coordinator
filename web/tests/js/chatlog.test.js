// Node test of the chat list bookkeeping (static/chatlog.js): run by test_frontend.py.
"use strict";
const assert = require("node:assert/strict");
const test = require("node:test");
const { ChatLog, atBottom, anchoredTop, groupTurns, clipLines, autoLoadOlder } = require("../../coord_web/static/chatlog.js");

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

const shape = (turns) => turns.map((t) => [t.speaker, t.continues, t.items.map((i) => i.id).join(",")]);

test("groupTurns() puts consecutive items of one speaker under one header", () => {
  const items = [
    { id: "u1", kind: "user" }, { id: "u2", kind: "user" },
    { id: "a1", kind: "assistant" }, { id: "t1", kind: "tool" }, { id: "r1", kind: "result" }, { id: "a2", kind: "assistant" },
    { id: "s1", kind: "shell" }, { id: "o1", kind: "shell_output" }, { id: "s2", kind: "shell" }, { id: "o2", kind: "shell_output" },
    { id: "a3", kind: "assistant" },
  ];
  assert.deepEqual(shape(groupTurns(items)), [
    ["you", false, "u1,u2"],
    ["coordinator", false, "a1,t1,r1,a2"], // tool calls and results stay in the coordinator's turn
    ["ran", false, "s1,o1,s2,o2"],
    ["coordinator", false, "a3"],
  ]);
});

test("groupTurns() continues the turn on screen and events end a turn", () => {
  const items = [{ id: "a1", kind: "assistant" }, { id: "e1", kind: "event" }, { id: "a2", kind: "assistant" }, { id: "e2", kind: "event" }, { id: "e3", kind: "event" }];
  assert.deepEqual(shape(groupTurns(items, "coordinator")), [
    ["coordinator", true, "a1"], ["event", false, "e1"], ["coordinator", false, "a2"], ["event", false, "e2"], ["event", false, "e3"],
  ]);
  assert.deepEqual(shape(groupTurns([{ id: "u", kind: "user" }], "coordinator")), [["you", false, "u"]]);
  // a result arriving in the next batch joins the open turn
  assert.deepEqual(shape(groupTurns([{ id: "r", kind: "result" }, { id: "a", kind: "assistant" }], "coordinator")), [["coordinator", true, "r,a"]]);
  assert.deepEqual(groupTurns([]), []);
});

test("clipLines() keeps the first lines and says how many there are", () => {
  const text = Array.from({ length: 45 }, (_, i) => `line ${i}`).join("\n");
  const c = clipLines(text);
  assert.equal(c.total, 45);
  assert.equal(c.more, true);
  assert.equal(c.text.split("\n").length, 40);
  assert.deepEqual(clipLines("one"), { text: "one", total: 1, more: false });
});

test("autoLoadOlder() never pages back while the chat is hidden", () => {
  const on = { connected: true, clientHeight: 600, scrollTop: 40, scrollHeight: 3000, hasOlder: true, busy: false, failed: false };
  assert.equal(autoLoadOlder(on), true); // near the top
  assert.equal(autoLoadOlder({ ...on, scrollTop: 900 }), false); // reading further down
  assert.equal(autoLoadOlder({ ...on, scrollTop: 900, scrollHeight: 605 }), true); // a short view gets filled
  // detached (another view) or not laid out: every number is 0, which used to look like "at the top, short view"
  assert.equal(autoLoadOlder({ ...on, connected: false, clientHeight: 0, scrollTop: 0, scrollHeight: 0 }), false);
  assert.equal(autoLoadOlder({ ...on, clientHeight: 0, scrollTop: 0, scrollHeight: 0 }), false);
  assert.equal(autoLoadOlder({ ...on, hasOlder: false }), false);
  assert.equal(autoLoadOlder({ ...on, busy: true }), false);
  assert.equal(autoLoadOlder({ ...on, failed: true }), false);
});
