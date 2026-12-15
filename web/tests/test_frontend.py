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
    r = subprocess.run([NODE, "--test", str(HERE / "js" / "chatlog.test.js")], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
