"""Data the redesigned page shows that v1 did not: per-project running counts and needs items in the overview
(left rail, cross-project queue), a project's recent events (from coord's events.jsonl, read-only), the latest
ledger decision, and the vendored fonts behind the same login."""

from __future__ import annotations

import json
import re
from pathlib import Path

from fakes import jl

from coord_web import state


def test_overview_carries_running_counts_and_the_needs_items(app, herdr):
    o = {p["name"]: p for p in app.overview()["projects"]}
    a = o["alpha"]
    assert a["running"] == 1  # t-run is working; t-dialog is at a dialog, so it counts under needs
    att = a["attention"]
    assert [d["task"] for d in att["dialogs"]] == ["t-dialog"] and att["dialogs"][0]["pane"] == "w1:p3"
    assert [b["task"] for b in att["blocked"]] == ["t-blocked"]
    assert [f["task"] for f in att["failed"]] == ["t-fail"]
    assert [(t["id"], t["cmd"]) for t in att["todos"]] == [(1, "git push")]
    assert a["needs"] == len(att["dialogs"]) + len(att["blocked"]) + len(att["failed"]) + len(att["todos"])
    assert o["beta"]["running"] == 0 and o["beta"]["attention"] == {
        "dialogs": [],
        "blocked": [],
        "failed": [],
        "todos": [],
    }


def test_running_leaves_out_stopped_and_gone_workers(app, herdr):
    herdr.panes["w1:p2"]["agent_status"] = "idle"  # stopped without a report
    assert app.store.needs("alpha", app.panes(max_age=0))["running"] == 0
    del herdr.panes["w1:p2"]  # pane gone
    assert app.store.needs("alpha", app.panes(max_age=0))["running"] == 0


def _ev(minute, kind, text, source="coord"):
    return {"ts": f"2026-12-14T10:{minute:02d}:00-06:00", "source": source, "kind": kind, "task": "t-run", "text": text}


def _events(world, *rows):
    (world.root / "projects" / "alpha" / "events.jsonl").write_text(jl(*rows))


def test_recent_events_are_the_meaningful_kinds_newest_first(app, world):
    _events(
        world,
        _ev(0, "task_added", "Run"),
        _ev(1, "worker_pane", "pane"),
        _ev(2, "observe", "x", "watcher"),
        _ev(5, "ready_for_review", "ready_for_review: built it", "watcher"),
        _ev(6, "review", "PASS by agy"),
        _ev(7, "redirect", "a prompt"),
        _ev(8, "state", "-> validated"),
    )
    ev = app.project_view("alpha")["events"]
    assert [(e["kind"], e["text"]) for e in ev] == [
        ("state", "-> validated"),
        ("review", "PASS by agy"),
        ("ready_for_review", "ready_for_review: built it"),
        ("task_added", "Run"),
    ]
    assert ev[0] == {"ts": "2026-12-14T10:08:00-06:00", "task": "t-run", "kind": "state", "text": "-> validated"}


def test_recent_events_read_only_the_tail_and_tolerate_junk(app, world, monkeypatch):
    monkeypatch.setattr(state, "EVENTS_TAIL", 400)
    rows = [_ev(i, "running", f"r{i}", "watcher") for i in range(30)]
    path = world.root / "projects" / "alpha" / "events.jsonl"
    path.write_text(jl(*rows) + "not json\n" + json.dumps([1, 2]) + "\n")
    ev = app.store.events("alpha")
    assert ev and ev[0]["text"] == "r29"
    assert all(e["text"].startswith("r") for e in ev)  # the cut first line was dropped, not misparsed
    assert len(ev) < 30  # only the tail was read
    assert app.store.events("alpha", limit=2) == ev[:2]


def test_recent_events_without_a_file_or_with_long_text(app, world):
    assert app.store.events("beta") == []
    _events(world, {"kind": "blocked", "task": "t", "text": "x" * 1000})
    assert len(app.store.events("alpha")[0]["text"]) == 300


def test_ledger_streams_carry_the_latest_decision(app, world):
    ledger = world.root / "projects" / "alpha" / "streams" / "web" / "ledger.md"
    assert app.store.streams("alpha")[0]["decision"] == "A"
    ledger.write_text("# Ledger: web\n\n## Decisions\n\n- first\n- **second** one\n\n## Next\n\nx\n")
    assert app.store.streams("alpha")[0]["decision"] == "**second** one"
    ledger.write_text("# Ledger: web\n\n## Next\n\nx\n")
    assert app.store.streams("alpha")[0]["decision"] == ""


def test_events_and_overview_reads_change_no_coord_file(app, world):
    _events(world, {"kind": "state", "task": "t-run", "text": "-> validated"})
    before = {p: p.read_bytes() for p in world.root.rglob("*") if p.is_file()}
    app.overview()
    app.project_view("alpha")
    after = {p: p.read_bytes() for p in world.root.rglob("*") if p.is_file() and p.name != "web-audit.jsonl"}
    assert {p: b for p, b in before.items() if p.name != "web-audit.jsonl"} == after


FONTS = [
    "/static/fonts/atkinson-hyperlegible-next/atkinson-hyperlegible-next-latin-400-normal.woff2",
    "/static/fonts/atkinson-hyperlegible-next/atkinson-hyperlegible-next-latin-700-normal.woff2",
    "/static/fonts/jetbrains-mono/jetbrains-mono-latin-500-normal.woff2",
]


def test_fonts_are_served_locally_as_woff2_behind_the_login(server):
    for path in FONTS:
        r, _ = server.anon.get(path)
        assert r.status == 401
        r, body = server.client.get(path)
        assert r.status == 200 and r.getheader("Content-Type") == "font/woff2"


def test_page_files_exist_and_load_no_remote_resource(server):
    r, page = server.client.get("/")
    assert r.status == 200
    assert "http://" not in page and "https://" not in page
    css, _ = server.client.get("/static/css/tokens.css")
    assert css.status == 200
    r, text = server.client.get("/static/css/tokens.css")
    assert "font-display:swap" in text.replace(" ", "") and "url(http" not in text


def test_new_project_fields_are_on_the_project_endpoint(server, world):
    _events(world, {"kind": "review", "task": "t-run", "text": "FAIL by agy"})
    r, v = server.client.get("/api/project/alpha")
    assert r.status == 200 and v["events"][0]["text"] == "FAIL by agy"
    assert v["streams"][0]["decision"] == "A"
    r, o = server.client.get("/api/overview")
    assert r.status == 200 and o["projects"][0]["running"] == 1 and "attention" in o["projects"][0]


CSS = Path(__file__).resolve().parents[1] / "coord_web" / "static" / "css"


def test_no_button_rule_lowers_the_40px_target():
    """Accessibility: no stylesheet rule for buttons sets a min-height (or height) under 40 px."""
    bad = []
    for sheet in CSS.glob("*.css"):
        text = re.sub(r"/\*.*?\*/", "", sheet.read_text(), flags=re.S)
        for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", text):
            # only rules that style the button itself (not an icon inside it)
            targets = [re.split(r"[\s>+~]+", part.strip())[-1] for part in selector.split(",")]
            if not any(re.search(r"\.btn\b|^button\b", t) for t in targets):
                continue
            for prop, px in re.findall(r"(?<![-\w])(min-height|height)\s*:\s*(\d+)px", body):
                if int(px) < 40:
                    bad.append(f"{sheet.name}: {selector.strip()} {prop}:{px}px")
    assert not bad, bad


def test_project_status_line_has_a_full_width_row_at_every_width():
    layout = (CSS / "layout.css").read_text()
    assert re.search(r"\.page-status \{grid-column:1/-1", layout)
    wide = layout[layout.index("@media (min-width:1440px) {") :]
    wide = wide[: wide.index("\n}")]
    assert ".project-view>.page-status {grid-row:2}" in wide
    for part in ("#needs {grid-row:3}", ".conversation-row {grid-row:4}", ".side-feed {grid-row:3/5}"):
        assert part in wide
