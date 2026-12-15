"""Transcript -> chat items: text, tool calls and results, harness insertions, partial lines, model and context."""

from __future__ import annotations

import json

from conftest import jl, transcript_rows

from coord_web.transcript import TranscriptReader, entry_items, find_transcript, tool_summary


def test_text_and_tool_calls(world):
    r = TranscriptReader(world.transcript)
    items = r.read_new()
    assert [i["kind"] for i in items] == ["user", "assistant", "tool", "result"]
    assert items[0]["text"] == "Start the spike"
    assert items[1]["text"] == "Starting **now**."  # thinking blocks are left out
    tool = items[2]
    assert tool["id"] == "toolu_1" and tool["name"] == "Bash" and tool["summary"] == "coord task add x"
    assert json.loads(tool["input"]) == {"command": "coord task add x"}
    assert items[3]["tool_use_id"] == "toolu_1" and items[3]["text"] == "created x" and not items[3]["error"]


def test_sidechain_meta_and_system_entries_are_left_out(world):
    texts = [i.get("text") for i in TranscriptReader(world.transcript).read_new()]
    assert "subagent prompt" not in texts and not any("caveat" in (t or "") for t in texts)


def test_model_effort_and_context_as_coord_computes_them(world):
    r = TranscriptReader(world.transcript)
    r.read_new()
    info = r.info()
    assert info["model"] == "claude-opus-5-5" and info["effort"] == "medium"
    assert info["context"] == {"tokens": 180000, "window": 1_000_000} and info["context_pct"] == 18


def test_partial_lines_wait_for_their_newline(world):
    r = TranscriptReader(world.transcript)
    r.read_new()
    line = json.dumps({"type": "user", "uuid": "u9", "message": {"content": "second message"}})
    with open(world.transcript, "a") as fh:
        fh.write(line[:20])
    assert r.read_new() == []
    with open(world.transcript, "a") as fh:
        fh.write(line[20:])
    assert r.read_new() == []  # still no newline
    with open(world.transcript, "a") as fh:
        fh.write(
            "\n" + jl({"type": "assistant", "uuid": "a9", "message": {"content": [{"type": "text", "text": "ok"}]}})
        )
    assert [(i["kind"], i["text"]) for i in r.read_new()] == [("user", "second message"), ("assistant", "ok")]
    assert r.read_new() == []


def test_tail_starts_at_a_line_boundary(world):
    big = jl(*[{"type": "user", "uuid": f"x{i}", "message": {"content": f"m{i}"}} for i in range(200)])
    world.transcript.write_text(big)
    items = TranscriptReader(world.transcript, tail_bytes=500).read_new()
    assert items and items[-1]["text"] == "m199"
    assert all(i["text"].startswith("m") for i in items)  # no item from a cut line


def test_harness_insertions_become_events_or_go():
    cmd = {
        "type": "user",
        "uuid": "c",
        "message": {"content": "<command-name>/clear</command-name>\n<command-args></command-args>"},
    }
    assert entry_items(cmd) == [{"kind": "event", "id": "c", "ts": None, "text": "ran /clear"}]
    note = {"type": "user", "uuid": "n", "message": {"content": "<task-notification><summary>Wait done</summary>"}}
    assert entry_items(note)[0]["text"] == "Wait done"
    rem = {"type": "user", "uuid": "r", "message": {"content": [{"type": "text", "text": "<system-reminder>x"}]}}
    assert entry_items(rem) == []
    compact = {"type": "user", "uuid": "k", "isCompactSummary": True, "message": {"content": "summary..."}}
    assert entry_items(compact)[0]["text"] == "context compacted"
    synth = {
        "type": "assistant",
        "uuid": "s",
        "message": {"model": "<synthetic>", "content": [{"type": "text", "text": "API Error"}]},
    }
    assert entry_items(synth)[0]["kind"] == "event"


def test_tool_errors_and_long_results():
    res = {
        "type": "user",
        "uuid": "e",
        "message": {
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "t",
                    "is_error": True,
                    "content": [{"type": "text", "text": "y" * 5000}],
                }
            ]
        },
    }
    item = entry_items(res)[0]
    assert item["error"] and len(item["text"]) < 2100 and "more chars" in item["text"]


def test_tool_summary_prefers_description():
    assert tool_summary("Bash", {"command": "ls", "description": "List files"}) == "List files"
    assert tool_summary("Read", {"file_path": "/a/b"}) == "/a/b"
    assert tool_summary("X", {"n": 1}) == ""


def test_find_transcript_rejects_odd_session_ids(world):
    assert find_transcript(world.claude, "../../etc/passwd") is None
    assert find_transcript(world.claude, None) is None
    assert find_transcript(world.claude, "11111111-2222-3333-4444-555555555555") == world.transcript


def test_fixture_rows_round_trip():
    assert len(transcript_rows()) == 6
