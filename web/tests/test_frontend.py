"""Front-end checks: Markdown sanitising in headless Chromium, and the chat list logic in Node.

Skipped when Chromium/Chrome or Node is not installed."""

from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
CHROME = next(
    (
        shutil.which(b)
        for b in ("chromium", "chromium-browser", "google-chrome-stable", "google-chrome")
        if shutil.which(b)
    ),
    None,
)
NODE = shutil.which("node")


@pytest.fixture(scope="module")
def rendered(tmp_path_factory):
    if not CHROME:
        pytest.skip("no Chromium or Chrome")
    profile = tmp_path_factory.mktemp("chrome")
    short = Path(tempfile.mkdtemp(prefix="cw-", dir="/tmp"))  # Chromium's singleton socket path must be short
    cmd = [
        CHROME, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
        f"--user-data-dir={profile}", "--virtual-time-budget=3000", "--dump-dom",
        (HERE / "js" / "sanitize.html").as_uri(),
    ]  # fmt: skip
    try:
        env = {**os.environ, "HOME": str(profile), "TMPDIR": str(short)}
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60, env=env)
    finally:
        shutil.rmtree(short, ignore_errors=True)
    m = re.search(r'<pre id="out">(.*?)</pre>', r.stdout, re.S)
    assert m, f"no output from Chromium: {r.stderr[-2000:]}"
    assert m.group(1) != "pending", "the harness did not finish"
    return json.loads(html.unescape(m.group(1)))


def test_nothing_ran(rendered):
    assert rendered["__pwned"] == 0


@pytest.mark.parametrize("case", ["script", "script_block", "onerror", "onerror_block", "svg", "iframe", "form"])
def test_raw_html_is_shown_as_text_not_elements(rendered, case):
    r = rendered[case]
    assert not set(r["tags"]) & {"script", "img", "svg", "iframe", "form", "button"}, r["html"]
    assert r["on_attrs"] == [], r["html"]


def test_script_text_stays_visible(rendered):
    assert "<script>window.__pwned = 1</script>" in rendered["script"]["text"]


@pytest.mark.parametrize(
    "case", ["js_link", "js_link_case", "js_link_entity", "js_ref_link", "data_link", "image_js", "relative"]
)
def test_dangerous_link_targets_are_dropped(rendered, case):
    assert all(re.match(r"https?:|mailto:", h) for h in rendered[case]["hrefs"]), rendered[case]["html"]


def test_raw_anchor_is_inert_text(rendered):
    r = rendered["raw_anchor"]
    assert "a" not in r["tags"] and r["on_attrs"] == [] and 'onclick="window.__pwned=11"' in r["text"]


def test_images_become_links(rendered):
    r = rendered["image"]
    assert "img" not in r["tags"] and r["hrefs"] == ["https://evil.example/cat.png"] and "a cat" in r["text"]


@pytest.mark.parametrize("case", ["autolink", "link", "image"])
def test_links_open_in_a_new_tab_without_opener(rendered, case):
    assert rendered[case]["links"] and all(
        lk == {"target": "_blank", "rel": "noopener noreferrer"} for lk in rendered[case]["links"]
    )


def test_code_fence_keeps_its_text_and_label(rendered):
    r = rendered["fence"]
    assert r["code_label"] == "bash" and "script" not in r["tags"]
    assert "echo '<script>window.__pwned=13</script>'" in r["text"]
    assert rendered["fence_nolang"]["code_label"] == "text" and "b" not in rendered["fence_nolang"]["tags"]
    assert rendered["fence_nolang"]["code_head"] == "text"


def test_one_line_shell_samples_get_a_prompt_and_others_a_header(rendered):
    one = rendered["fence"]
    assert one["code_single"] and one["code_prompt"] == "$" and one["code_head"] is None
    multi = rendered["fence_multi"]
    assert not multi["code_single"] and multi["code_head"] == "bash" and "make lint" in multi["text"]


def test_tables_scroll_in_a_box_and_cells_are_sanitised(rendered):
    r = rendered["table"]
    assert r["in_table_wrap"] and "img" not in r["tags"] and r["on_attrs"] == []


def test_task_lists_render_disabled_checkboxes(rendered):
    assert rendered["tasks"]["checkboxes"] == [{"type": "checkbox", "disabled": True}] * 2


def test_inline_code_and_headings(rendered):
    assert "code" in rendered["inline_code"]["tags"] and "rm -rf <dir>" in rendered["inline_code"]["text"]
    assert "h1" in rendered["heading"]["tags"]


def test_style_attributes_are_not_rendered(rendered):
    r = rendered["style_attr"]
    assert r["tags"] == [] and r["on_attrs"] == [] and "style=" in r["text"]


def test_chat_list_logic_in_node():
    if not NODE:
        pytest.skip("no Node")
    tests = [str(HERE / "js" / "chatlog.test.js"), str(HERE / "js" / "ledgerdoc.test.js")]
    r = subprocess.run([NODE, "--test", *tests], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]


# ---------------------------------------------------------------- the UI in a real browser (tests/js/polls.mjs)
@pytest.fixture(scope="module")
def browser(tmp_path_factory):
    """One headless Chromium run over the demo sample, served in-process; one worker pane flips working/idle so polls
    really redraw regions. Returns polls.mjs's output: {results, logs}."""
    import threading
    import time

    from conftest import PORT, FakeHerdr
    from demo_world import make_demo_world

    from coord_web.app import Config
    from coord_web.server import build

    if not CHROME or not NODE:
        pytest.skip("needs Chromium/Chrome and Node")
    with pytest.MonkeyPatch.context() as mp:
        for k in ("COORD_ROLE", "COORD_TASK", "COORD_HOME", "HERDR_WORKSPACE_ID"):
            mp.delenv(k, raising=False)
        world = make_demo_world(tmp_path_factory.mktemp("demo"), mp.setenv)
        herdr = FakeHerdr()
        herdr.panes, herdr.screens = world["panes"], world["screens"]
        port = PORT + 6
        cfg = Config(
            root=world["root"], socket=herdr.address, claude_projects=world["claude"],
            coord_bin=str(world["bindir"] / "coord"), coordinator_bin=str(world["bindir"] / "coord-coordinator"),
            port=port, herdr_bin="/bin/false",
        )  # fmt: skip
        srv, _app, auth = build(cfg)
        threading.Thread(target=srv.serve_forever, args=(0.05,), daemon=True).start()
        stop = threading.Event()

        def flip() -> None:
            while not stop.wait(0.7):
                p = herdr.panes.get("w6:p1")
                if p:
                    p["agent_status"] = "idle" if p["agent_status"] == "working" else "working"

        threading.Thread(target=flip, daemon=True).start()
        time.sleep(0.1)
        profile = Path(tempfile.mkdtemp(prefix="cwp-", dir="/tmp"))  # Chromium's singleton socket path must be short
        try:
            env = {**os.environ, "HOME": str(profile), "TMPDIR": str(profile)}
            login = f"http://127.0.0.1:{port}/login?token={auth.login_token}"
            cmd = [NODE, str(HERE / "js" / "polls.mjs"), CHROME, login, str(profile / "p")]
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=150, env=env)
        finally:
            shutil.rmtree(profile, ignore_errors=True)
            stop.set()
            srv.shutdown()
            srv.server_close()
            herdr.close()
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert "error" not in out["results"], out["results"].get("error")
    return out


def test_polls_keep_focus_scroll_and_openers(browser):
    """Each poll-driven region: focus an element (and scroll), let two polls pass, and nothing moved or leaked."""
    res = browser["results"]
    bad = []
    regions = ("rail", "workers", "detail", "queue", "events", "ledger", "stream-picker", "worker-rows", "queue-chat")
    for name in (*regions, "inbox", "terminals-dialog", "terminals-page"):
        c = res[name]
        moved = c.get("scroll") and c["scroll"][0] != c["scroll"][1]
        if "error" in c or not c["sameKey"] or moved or c["menus"] != [0, 0]:
            bad.append((name, c))
    for name in ("workers", "detail", "events", "ledger", "stream-picker"):  # their data did not change: the same node
        if not res[name].get("sameNode"):
            bad.append((name, "rebuilt", res[name]))
    for name in ("opener-detail", "opener-queue", "opener-drawer"):
        if not res[name]["sameKey"] or res[name]["menus"] != [0, 0]:
            bad.append((name, res[name]))
    if res["drawer"] != {"open": True, "detail": True, "title": "schema-check"}:
        bad.append(("drawer", res["drawer"]))
    if res["opener-inbox"] is not True:
        bad.append(("opener-inbox", res["opener-inbox"]))
    if res["menu-open"] != {"open": True, "triggerConnected": True}:
        bad.append(("menu-open", res["menu-open"]))
    if res["menu-closed"] != {"menus": 0}:
        bad.append(("menu-closed", res["menu-closed"]))
    if res["filter-arrow"] != {"open": True, "focused": "mono"}:
        bad.append(("filter-arrow", res["filter-arrow"]))
    if res["filter-enter"]["open"] or not res["filter-enter"]["focused"].startswith("Filters"):
        bad.append(("filter-enter", res["filter-enter"]))
    assert not bad, bad
    assert browser["logs"] == []


def test_each_view_has_one_job(browser):
    """Overview: workers; Coordinator: the chat; Ledger: the ledger. No Switch project button anywhere."""
    res = browser["results"]
    base = {"switchProject": False, "chat": False, "workers": False, "ledger": False}
    assert res["view-overview"] == {**base, "view": "overview", "workers": True, "feed": ["Needs you", "Recent events"]}
    assert res["view-coordinator"] == {**base, "view": "chat", "chat": True, "feed": ["Needs you", "Workers"]}
    assert res["view-ledger"] == {**base, "view": "ledger", "ledger": True, "feed": ["Needs you", "Recent events"]}
    lp = res["ledger-parts"]
    assert lp["parts"] == ["next", "state", "decisions", "facts", "log"]
    assert lp["firstLog"].startswith("2026-12-14 14:40") and lp["logShown"] == 15 and lp["older"] == "Show 1 older"
    assert lp["sources"] == [
        "Source: user, 2026-12-10",
        "Source: ledger-export result.md",
        "Source: review FAIL by agy",
    ]


def test_ledger_streams_switch_in_place_and_never_show_another_streams_text(browser):
    res = browser["results"]
    # the picker link keeps focus, the right column keeps its scroll, the view is not re-mounted
    assert res["stream-switch"] == {"focus": "export-migration", "columnScroll": [60, 60], "sameView": True}
    # reconciliation's slow answer arrives after the switch back to export-migration: it is dropped
    assert res["stream-race"]["current"] == "export-migration" and "retry cursor" in res["stream-race"]["next"]
    # reconciliation was loaded earlier: its own last text stays, under an in-place error
    err = res["stream-error"]
    assert err["current"] == "reconciliation" and "Could not refresh reconciliation" in err["error"]
    assert "Compare the next two daily exports" in err["next"]
    # export-migration fails too: its own last text, never reconciliation's
    kept = res["stream-error-kept"]
    assert kept["current"] == "export-migration" and "Could not refresh export-migration" in kept["error"]
    assert "retry cursor" in kept["next"]


def test_focus_lands_where_each_overlay_flow_leads(browser):
    """Go to chat, Tell the coordinator (from another view and on the chat itself) and Discard draft: every dialog
    closes and focus ends in the composer; Keep editing returns to the Discard button."""
    f = browser["results"]["focus-flows"]
    composer = lambda project, draft="": {"dialogs": 0, "view": "chat", "focus": f"msg-{project}", "draft": draft}  # noqa: E731
    assert f["go-to-chat"] == composer("payments-api")
    assert f["tell-from-overview"] == composer("reporting")
    assert f["tell-on-chat"] == composer("reporting")
    assert f["keep-draft"] == {"dialogs": 0, "view": "chat", "focus": "discard-button", "draft": "half a thought"}
    assert f["discard-draft"] == composer("payments-api")


def test_needs_you_shows_this_projects_items(browser):
    res = browser["results"]
    for project in ("payments-api", "reporting"):
        q = res[f"queue-{project}"]
        assert q["keys"] and all(k.startswith(f"{project}|") for k in q["keys"]), q
        assert q["num"] == str(len(q["keys"])) and q["all"] == "All projects (7)", q


def test_chat_turns_and_bang_commands(browser):
    res = browser["results"]
    t = res["turns"]
    assert t["speakers"] == ["you:You", "coordinator:Coordinator", "ran:You ran", "you:You", "coordinator:Coordinator"]
    assert t["headsWithTime"] and t["toolsInCoordinator"] and not t["caveat"]
    # at 1600 px: your turns (You, You ran) on the right, at most 70% wide, header right-aligned, text left-aligned;
    # the coordinator's on the left at the transcript's full width
    for turn in res["sides-1600"]:
        if turn["speaker"] in ("you", "ran"):
            assert turn["right"] == 0 and turn["left"] > 0 and turn["share"] <= 70, repr(turn)
            assert turn["headRight"] and turn["textAlign"] in ("left", "start"), repr(turn)
        else:
            assert turn["left"] == 0 and turn["right"] == 0 and turn["share"] == 100, turn
    # below 720 px every turn takes the full width
    assert all(turn["left"] == 0 and turn["right"] == 0 for turn in res["sides-700"]), res["sides-700"]
    sh = res["shell"]
    assert sh["cmd"] == "$ git -C exports log --oneline -3" and sh["closed"]
    assert sh["shown"] == 40 and sh["label"] == "Show all 60 lines" and sh["all"] == 60
    assert sh["literal"] and sh["elements"] == 0 and not sh["ran"]  # the output is text: no element, nothing ran
    assert sh["errors"] == "warning: 2 commits not pushed"
