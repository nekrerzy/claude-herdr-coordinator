"""Chat follow-up: paging older messages, the older-page endpoint, Bash commands on tool chips."""

from __future__ import annotations

import json

import pytest
from conftest import jl
from fakes import SESSION
from test_streams import sse

from coord_web import transcript as tr
from coord_web.transcript import TranscriptReader, read_before


def msg(i: int, pad: int = 0) -> dict:
    return {"type": "user", "uuid": f"u{i}", "message": {"content": f"message {i}" + " " * pad + "."}}


@pytest.fixture
def long_transcript(tmp_path):
    path = tmp_path / "t.jsonl"
    path.write_text(jl(*[msg(i, pad=200) for i in range(100)]))
    return path


def texts(items):
    return [it["text"].split(" ")[1].rstrip(".") for it in items]


def test_paging_back_covers_every_message_once_in_order(long_transcript):
    reader = TranscriptReader(long_transcript, tail_bytes=3000)
    pages = [reader.read_new()]
    assert 0 < reader.start < long_transcript.stat().st_size
    start = reader.start
    while start:
        items, new_start = read_before(long_transcript, start, max_bytes=2500)
        assert new_start < start, "every page moves back"
        pages.insert(0, items)
        start = new_start
    assert texts([it for page in pages for it in page]) == [str(i) for i in range(100)]


def test_window_starts_on_a_line_boundary(long_transcript):
    data = long_transcript.read_bytes()
    for tail in (1, 250, 999, 3000, len(data) + 10):
        start = TranscriptReader(long_transcript, tail_bytes=tail).start
        assert start == 0 or data[start - 1 : start] == b"\n"


def test_a_line_longer_than_a_page_still_pages_back(tmp_path):
    path = tmp_path / "t.jsonl"
    path.write_text(jl(msg(0), msg(1, pad=5000), msg(2)))
    reader = TranscriptReader(path, tail_bytes=100)
    assert texts(reader.read_new()) == ["2"]
    items, start = read_before(path, reader.start, max_bytes=100)
    assert texts(items) == ["1"] and 0 < start < reader.start
    items, start = read_before(path, start, max_bytes=100)
    assert texts(items) == ["0"] and start == 0


def test_bash_tool_items_carry_the_command(tmp_path):
    items = tr.entry_items(
        {
            "type": "assistant",
            "uuid": "a",
            "message": {"content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls -la"}}]},
        }
    )
    assert items[0]["command"] == "ls -la" and json.loads(items[0]["input"]) == {"command": "ls -la"}


def test_reset_event_gives_the_window_start(server, world, monkeypatch):
    monkeypatch.setattr(tr, "TAIL_BYTES", 300)
    with open(world.transcript, "a") as fh:
        fh.write(jl(*[msg(i, pad=100) for i in range(10)]))
    reset = sse(server, "/api/project/alpha/chat", want=1)[0]
    assert reset[0] == "reset" and reset[1]["session_id"] == SESSION
    assert 0 < reset[1]["start"] < world.transcript.stat().st_size


def test_older_endpoint_returns_the_page_before(server, world):
    data = world.transcript.read_bytes()
    before = data.index(b"\n") + 1  # everything after the first line is "loaded"
    r, body = server.client.get(f"/api/project/alpha/chat/older?session={SESSION}&before={len(data)}")
    assert r.status == 200 and body["start"] == 0 and body["items"][0]["text"] == "Start the spike"
    r, body = server.client.get(f"/api/project/alpha/chat/older?session={SESSION}&before={before}")
    assert r.status == 200 and [i["text"] for i in body["items"]] == ["Start the spike"]


def test_older_endpoint_refuses_another_session_and_needs_login(server):
    r, body = server.client.get("/api/project/alpha/chat/older?session=other&before=10")
    assert r.status == 409 and "reload" in body["error"]
    r, _ = server.client.get("/api/project/nope/chat/older?session=x&before=10")
    assert r.status in (400, 404)
    anon = type(server.client)(server.port)
    r, _ = anon.get(f"/api/project/alpha/chat/older?session={SESSION}&before=10")
    assert r.status == 401
