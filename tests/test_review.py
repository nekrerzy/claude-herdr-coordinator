"""`coord review`: the agy evidence reviewer, its Claude fallback, the verdict schema and the sandbox settings.

Fake `agy` and `claude` executables on PATH stand in for the real CLIs; they emit the stream-json shapes observed
from agy 1.5.21 and Claude Code 2.1.333 and log how they were called.
"""

import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from test_coord import coord, make_repo, run  # noqa: F401 - `coord` is the shared fixture
from test_projects import tree_hash

VALID = {
    "verdict": "PASS",
    "summary": "a.txt says two; the validation command passed.",
    "findings": [],
    "commands": [{"cmd": "grep -q two a.txt", "exit_code": 0, "output_tail": ""}],
}
FINDING = {"file": "r/a.txt", "line": 1, "summary": "says three", "failure_scenario": "grep two -> exit 1"}

FAKE_AGY = r"""#!PYTHON
import json, os, sys, uuid
args = sys.argv[1:]
log = os.environ["FAKE_REVIEW_LOG"]
with open(log, "a") as fh:
    fh.write(json.dumps({"tool": "agy", "args": args, "cwd": os.getcwd(), "tmpdir": os.environ.get("TMPDIR"),
                         "uv": [os.environ.get("UV_OFFLINE"), os.environ.get("UV_CACHE_DIR")]}) + "\n")
calls = sum(1 for line in open(log) if '"agy"' in line)
modes = os.environ.get("FAKE_AGY_MODES", "ok").split(",")
mode = modes[min(calls, len(modes)) - 1]
model = args[args.index("--model") + 1]
conv = args[args.index("--conversation") + 1] if "--conversation" in args else str(uuid.uuid4())
def emit(obj):
    print(json.dumps(obj), flush=True)
emit({"event": "init", "conversation_id": conv, "init": {"model": model, "cwd": os.getcwd()}})
emit({"event": "step_update", "step_update": {"step_type": "tool", "state": "ACTIVE", "tool_name": "run_command",
      "tool_info": {"parameters": {"CommandLine": "grep -q two a.txt"}}}})
result = {"conversation_id": conv, "status": "SUCCESS", "duration_seconds": 1.5, "num_turns": 1}
if mode == "ok":
    for name in os.listdir("."):  # the reviewer may write in its clones; that must never reach the worktree
        if os.path.isdir(os.path.join(name, ".git")):
            open(os.path.join(name, "a.txt"), "a").write("reviewer was here\n")
    verdict = json.loads(os.environ.get("FAKE_VERDICT") or "null")
    result["structured_output"] = verdict
    observed = os.environ.get("FAKE_AGY_OBSERVED") or model
    logs = os.path.join(os.environ["COORD_AGY_DIR"], "brain", conv, ".system_generated", "logs")
    os.makedirs(logs, exist_ok=True)
    with open(os.path.join(logs, "transcript.jsonl"), "w") as fh:
        fh.write(json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "model": observed}) + "\n")
    emit({"event": "result", "result": result})
elif mode == "badjson":
    result["structured_output"] = {"verdict": "MAYBE"}
    emit({"event": "result", "result": result})
elif mode == "fail":
    print("error: something broke", file=sys.stderr)
    emit({"event": "result", "result": {**result, "status": "ERROR", "error": "something broke",
          "finished_reason": "error"}})
    sys.exit(1)
elif mode == "quota":
    msg = "You have exhausted your quota on this model."
    print("error: " + msg, file=sys.stderr)
    print("AGY_ERROR: " + json.dumps({"short_error": msg, "status": "RESOURCE_EXHAUSTED", "retryable": False}),
          file=sys.stderr)
    emit({"event": "result", "result": {**result, "status": "ERROR", "error": msg, "finished_reason": "error"}})
    sys.exit(3)
elif mode == "timeout":
    print("AGY_ERROR: " + json.dumps({"status": "DEADLINE_EXCEEDED", "reason": "print_timeout"}), file=sys.stderr)
    emit({"event": "result", "result": {**result, "status": "ERROR", "finished_reason": "print_timeout",
          "error": "print timeout after 2400s with the turn still in progress; the response is partial"}})
    sys.exit(3)
"""

FAKE_CLAUDE = r"""#!PYTHON
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_REVIEW_LOG"], "a") as fh:
    rec = {"tool": "claude", "args": args, "cwd": os.getcwd(), "tmpdir": os.environ.get("TMPDIR"),
           "uv": [os.environ.get("UV_OFFLINE"), os.environ.get("UV_CACHE_DIR")]}
    fh.write(json.dumps(rec) + "\n")
model = args[args.index("--model") + 1]
session = args[args.index("--session-id") + 1]
def emit(obj):
    print(json.dumps(obj), flush=True)
emit({"type": "system", "subtype": "init", "model": model, "session_id": session})
emit({"type": "assistant", "message": {"model": model, "content": [
    {"type": "tool_use", "name": "Bash", "input": {"command": "grep -q two a.txt"}}]}})
if os.environ.get("FAKE_CLAUDE_MODE") == "fail":
    emit({"type": "result", "subtype": "error_during_execution", "is_error": True, "session_id": session})
    sys.exit(1)
verdict = json.loads(os.environ.get("FAKE_VERDICT") or "null")
emit({"type": "result", "subtype": "success", "is_error": False, "session_id": session, "duration_ms": 2500,
      "structured_output": verdict})
"""

FAKE_UV = r"""#!PYTHON
import json, os, sys
with open(os.environ["FAKE_REVIEW_LOG"], "a") as fh:
    fh.write(json.dumps({"tool": "uv", "args": sys.argv[1:], "cwd": os.getcwd()}) + "\n")
if os.environ.get("FAKE_UV_FAIL"):
    print("error: Failed to download `pytest==9.1.1`")
    sys.exit(2)
os.makedirs(".venv", exist_ok=True)
print("Installed 3 packages")
"""


def fakebin(tmp: Path, agy: bool = True) -> Path:
    """A PATH folder with the fakes (agy optional) plus git; nothing else, so the real CLIs are never reached."""
    path = tmp / ("fakebin" if agy else "fakebin-noagy")
    path.mkdir(exist_ok=True)
    tools = {"claude": FAKE_CLAUDE, "uv": FAKE_UV, **({"agy": FAKE_AGY} if agy else {})}
    for name, text in tools.items():
        (path / name).write_text(text.replace("PYTHON", sys.executable, 1))
        (path / name).chmod(0o755)
    (path / "git").symlink_to(shutil.which("git"))
    (path / "python3").symlink_to(sys.executable)  # the fake herdr's interpreter
    return path


@pytest.fixture
def rev(coord, monkeypatch):  # noqa: F811
    """A ready_for_review task `rv` with a worktree, one commit and a result.md; fakes on PATH."""
    repo = make_repo(coord.tmp / "repo")
    run(coord, "repo", "add", "r", str(repo))
    run(
        coord,
        "task",
        "add",
        "--id",
        "rv",
        "--title",
        "make a.txt say two",
        "--repo",
        "r",
        "--accept",
        "a.txt says two",
        "--validate",
        "grep -q two a.txt",
    )
    with coord.registry_edit() as reg:
        plan = coord.plan_repos(reg, reg["tasks"]["rv"], coord.load_policy())
        coord.ensure_worktree(plan[0])
        reg["tasks"]["rv"]["worktrees"] = plan
        coord.set_state(reg["tasks"]["rv"], "ready_for_review")
    wt = Path(plan[0]["worktree"])
    (wt / "a.txt").write_text("two\n")
    git = ["git", "-C", str(wt), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "commit", "-qam", "two"], check=True)
    (wt / "notes.txt").write_text("uncommitted\n")
    (coord.task_dir("rv") / "result.md").write_text("# Result\nDone; grep passes.\n")
    (coord.task_dir("rv") / "brief.md").write_text("# Task rv\nthe brief\n")
    monkeypatch.setenv("COORD_REVIEW_ROOT", str(coord.tmp / "review-root"))
    monkeypatch.setenv("COORD_AGY_DIR", str(coord.tmp / "agy-home"))
    monkeypatch.setattr(coord, "AGY_DIR", coord.tmp / "agy-home")
    monkeypatch.setenv("FAKE_REVIEW_LOG", str(coord.tmp / "review-calls.jsonl"))
    monkeypatch.setenv("FAKE_VERDICT", json.dumps(VALID))
    monkeypatch.setenv("PATH", str(fakebin(coord.tmp)))
    coord.wt = wt
    return coord


def calls(mod) -> list[dict]:
    path = mod.tmp / "review-calls.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def review(mod, capsys, *extra) -> tuple[dict, str]:
    capsys.readouterr()
    run(mod, "review", "rv", "--inline", *extra)
    return json.loads((mod.task_dir("rv") / "review.json").read_text()), capsys.readouterr().out


# ------------------------------------------------------------------ schema


def test_shipped_schema_and_the_model_subset(coord):  # noqa: F811
    full = coord.review_schema()
    assert set(full["required"]) == {"verdict", "summary", "findings", "commands", "reviewer", "fallback_reason"}
    assert set(full["properties"]["findings"]["items"]["required"]) == {"file", "line", "summary", "failure_scenario"}
    assert set(full["properties"]["commands"]["items"]["required"]) == {"cmd", "exit_code", "output_tail"}
    model = coord.review_schema(full=False)
    assert "reviewer" not in model["properties"] and "fallback_reason" not in model["required"]
    assert "$schema" not in model and model["additionalProperties"] is False
    assert coord.schema_errors(VALID, model) == []


@pytest.mark.parametrize(
    ("bad", "error"),
    [
        ({**VALID, "verdict": "MAYBE"}, "$.verdict: 'MAYBE' is not one of"),
        ({k: v for k, v in VALID.items() if k != "commands"}, "$: missing 'commands'"),
        ({**VALID, "extra": 1}, "$: unexpected 'extra'"),
        ({**VALID, "findings": [{**FINDING, "line": "1"}]}, "$.findings[0].line: expected integer"),
        ({**VALID, "findings": [{**FINDING, "line": -2}]}, "$.findings[0].line: -2 is below 0"),
        ({**VALID, "commands": [{"cmd": "x", "exit_code": True, "output_tail": ""}]}, "exit_code: expected integer"),
        (["not", "an", "object"], "$: expected object"),
    ],
)
def test_schema_validation_rejects(coord, bad, error):  # noqa: F811
    errors = coord.schema_errors(bad, coord.review_schema(full=False))
    assert any(error in e for e in errors), errors


# ------------------------------------------------------------------ prompt


def test_prompt_names_criteria_commands_clone_base_and_files(rev, capsys):
    review(rev, capsys, "--keep-scratch", "--run", "r1")
    ws = rev.tmp / "review-root" / "default" / "rv" / "r1"
    prompt = (ws / "REVIEW.md").read_text()
    reg = rev.load_registry()["tasks"]["rv"]
    base = reg["worktrees"][0]["base_commit"][:12]
    head = subprocess.run(["git", "-C", str(rev.wt), "rev-parse", "HEAD"], capture_output=True, text=True).stdout
    assert "- a.txt says two" in prompt
    assert "- `grep -q two a.txt` (run in `./r`)" in prompt
    assert f"git -C r diff {base}..HEAD" in prompt and head[:12] in prompt
    assert "1 uncommitted path(s)" in prompt
    assert "Judge against the acceptance criteria only" in prompt
    assert (ws / "WORKER_RESULT.md").read_text().startswith("# Result")
    assert (ws / "WORKER_BRIEF.md").read_text() == "# Task rv\nthe brief\n"
    clone = ws / "r"
    assert subprocess.run(["git", "-C", str(clone), "remote"], capture_output=True, text=True).stdout == ""
    base_full = reg["worktrees"][0]["base_commit"]
    assert subprocess.run(["git", "-C", str(clone), "cat-file", "-e", base_full]).returncode == 0
    assert (rev.task_dir("rv") / "review" / "r1" / "REVIEW.md").read_text() == prompt  # kept with the run's logs


# ------------------------------------------------------------- agy review


def test_agy_review_pass_records_verdict_and_leaves_worktree_untouched(rev, capsys):
    before = tree_hash(rev.wt)
    rec, out = review(rev, capsys, "--run", "r1")
    assert tree_hash(rev.wt) == before  # the fake reviewer wrote into its clone, never the worktree
    assert rec["verdict"] == "PASS" and rec["fallback_reason"] is None
    assert rec["reviewer"] == {
        "engine": "agy",
        "model": "gemini-4-neon-high",
        "requested_model": "gemini-4-neon-high",
        "effort": None,
        "session": rec["reviewer"]["session"],
        "model_source": "transcript",
        "duration_seconds": 1.5,
    }
    assert rec["reviewed"][0]["repo"] == "r" and rec["reviewed"][0]["uncommitted_paths"] == 1
    assert rev.schema_errors(rec, rev.review_schema()) == []
    assert not (rev.tmp / "review-root" / "default" / "rv" / "r1").exists()  # scratch clones removed
    md = (rev.task_dir("rv") / "review.md").read_text()
    assert md.startswith("# Review of rv: PASS") and "`grep -q two a.txt` → exit 0" in md
    assert "▶ run_command: grep -q two a.txt" in out  # the tab shows what the reviewer runs
    line = next(ln for ln in out.splitlines() if ln.startswith("coord set rv validated --evidence "))
    evidence = shlex.split(line)[-1]
    assert evidence.startswith("PASS by agy gemini-4-neon-high; grep -q two a.txt (exit 0)")
    assert rev.load_registry()["tasks"]["rv"]["state"] == "ready_for_review"  # coord review never sets the state
    [call] = calls(rev)
    assert call["tool"] == "agy" and call["cwd"] == str(rev.tmp / "review-root" / "default" / "rv" / "r1")
    assert call["tmpdir"] == call["cwd"] + "/.tmp"


def test_agy_command_line_and_settings(rev, capsys):
    review(rev, capsys, "--run", "r1")
    [call] = calls(rev)
    args = call["args"]
    run_dir = rev.task_dir("rv") / "review" / "r1"
    assert args[:3] == ["--model", "gemini-4-neon-high", "--sandbox"]
    assert args[args.index("--output-format") + 1] == "stream-json"
    assert args[args.index("--json-schema") + 1] == str(run_dir / "verdict.schema.json")
    assert args[args.index("--settings") + 1] == str(run_dir / "agy-settings.json")
    assert args[args.index("--mode") + 1] == "accept-edits"
    assert args[-2] == "-p" and "REVIEW.md" in args[-1]  # agy's -p takes the prompt as its value
    assert "--dangerously-skip-permissions" not in args
    settings = json.loads((run_dir / "agy-settings.json").read_text())
    assert settings["enableTerminalSandbox"] is True and settings["toolPermission"] == "proceed-in-sandbox"
    deny = settings["permissions"]["deny"]
    for rule in ("git push", "aws", "gcloud", "az", "kubectl", "helm", "terraform apply", "curl", "coord", "claude"):
        assert f"command({rule})" in deny
    assert f"write_file({rev.wt})" in deny and f"write_file({rev.HOME})" in deny
    assert f"write_file({rev.tmp / 'repo'})" in deny  # the source checkout too
    assert "read_url(*)" in deny and settings["permissions"]["allow"] == []
    schema = json.loads((run_dir / "verdict.schema.json").read_text())
    assert schema == rev.review_schema(full=False)


def test_bad_json_once_is_retried_in_the_same_conversation(rev, capsys, monkeypatch):
    monkeypatch.setenv("FAKE_AGY_MODES", "badjson,ok")
    rec, out = review(rev, capsys)
    first, second = calls(rev)
    assert "--conversation" not in first["args"]
    assert "--conversation" in second["args"] and "did not match the required JSON schema" in second["args"][-1]
    assert rec["reviewer"]["engine"] == "agy" and rec["fallback_reason"] is None
    assert "asking once more" in out


# ---------------------------------------------------------------- fallback


@pytest.mark.parametrize(
    ("modes", "reason"),
    [
        (None, "agy is not on PATH"),
        ("fail", "agy exited 1 (ERROR): something broke"),
        ("quota", "agy quota or rate limit: You have exhausted your quota on this model."),
        ("timeout", "agy timed out after 40 min"),
        ("badjson,badjson", "agy output failed the schema after one retry: $: missing 'summary'"),
    ],
)
def test_fallback_to_claude(rev, capsys, monkeypatch, modes, reason):
    if modes is None:
        monkeypatch.setenv("PATH", str(fakebin(rev.tmp, agy=False)))
        assert shutil.which("agy") is None
    else:
        monkeypatch.setenv("FAKE_AGY_MODES", modes)
    before = tree_hash(rev.wt)
    rec, out = review(rev, capsys, "--run", "fb")
    assert tree_hash(rev.wt) == before
    assert rec["fallback_reason"].startswith(reason)
    assert rec["reviewer"]["engine"] == "claude" and rec["reviewer"]["model"] == "claude-opus-5-5"
    assert rec["reviewer"]["requested_model"] == "claude-opus-5-5" and rec["reviewer"]["effort"] == "high"
    assert f"FALLBACK: the Claude reviewer ran because {reason}" in out
    md = (rev.task_dir("rv") / "review.md").read_text()
    assert "**Claude fallback reviewer** (not Gemini): " + reason in md
    line = next(ln for ln in out.splitlines() if ln.startswith("coord set rv validated --evidence "))
    assert "Claude fallback: " + reason in shlex.split(line)[-1]
    assert calls(rev)[-1]["tool"] == "claude"


def test_claude_command_line_and_settings(rev, capsys, monkeypatch):
    monkeypatch.setenv("FAKE_AGY_MODES", "fail")
    review(rev, capsys, "--run", "r1")
    call = calls(rev)[-1]
    args = call["args"]
    run_dir = rev.task_dir("rv") / "review" / "r1"
    assert args[:2] == ["-p", rev.REVIEW_KICKOFF]
    assert args[args.index("--permission-mode") + 1] == "dontAsk"
    assert args[args.index("--setting-sources") + 1] == ""
    assert json.loads(args[args.index("--json-schema") + 1]) == rev.review_schema(full=False)
    assert "Edit" in args[args.index("--disallowedTools") + 1].split(",")
    assert not any("bypass" in a or "dangerously" in a for a in args)
    assert call["tmpdir"] == "/tmp"  # short: Claude Code's sandbox sockets live there
    settings = json.loads((run_dir / "claude-settings.json").read_text())
    assert settings["sandbox"] == {
        "enabled": True,
        "failIfUnavailable": True,
        "autoAllowBashIfSandboxed": True,
        "allowUnsandboxedCommands": False,
    }
    deny = settings["permissions"]["deny"]
    assert {"Bash(git push:*)", "Bash(aws:*)", "Bash(kubectl:*)", "Edit", "Write", "WebFetch"} <= set(deny)


def test_both_reviewers_failing_is_an_error_not_a_verdict(rev, capsys, monkeypatch):
    monkeypatch.setenv("FAKE_AGY_MODES", "quota")
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "fail")
    capsys.readouterr()
    assert rev.main(["review", "rv", "--inline", "--run", "x1"]) == 1
    err = capsys.readouterr().err
    assert "the Claude fallback reviewer failed too" in err and "agy quota or rate limit" in err
    assert not (rev.task_dir("rv") / "review.json").exists()
    done = json.loads((rev.task_dir("rv") / "review" / "x1" / "done.json").read_text())
    assert done["ok"] is False and "failed too" in done["error"]


# ------------------------------------------------------------ verdict text


def test_fail_verdict_prints_a_prompt_for_the_worker(rev, capsys, monkeypatch):
    monkeypatch.setenv("FAKE_VERDICT", json.dumps({**VALID, "verdict": "FAIL", "findings": [FINDING]}))
    rec, out = review(rev, capsys)
    lines = out.splitlines()
    prompt = shlex.split(lines[lines.index("send back to the worker:") + 1])
    assert prompt[:3] == ["coord", "prompt", "rv"]
    assert "1) r/a.txt:1: says three Failure: grep two -> exit 1" in prompt[3]
    assert any(ln.startswith("coord set rv failed --evidence ") for ln in lines)
    assert "1. `r/a.txt:1` says three" in (rev.task_dir("rv") / "review.md").read_text()


def test_output_tail_is_capped(rev, capsys, monkeypatch):
    long = {**VALID, "commands": [{"cmd": "x", "exit_code": 0, "output_tail": "y" * 5000}]}
    monkeypatch.setenv("FAKE_VERDICT", json.dumps(long))
    rec, _ = review(rev, capsys)
    assert len(rec["commands"][0]["output_tail"]) == rev.REVIEW_TAIL_MAX


# ----------------------------------------------------------- verify / show


def test_verify_and_show_report_the_reviewer_model(rev, capsys, monkeypatch):
    with rev.registry_edit() as reg:  # verify walks tasks that had a worker
        reg["tasks"]["rv"]["worker"] = {"pane_id": "w1:p9", "session_id": "s-1", "model": "m", "effort": "e"}
    review(rev, capsys)
    run(rev, "verify", "rv")
    out = capsys.readouterr().out
    assert "rv: review PASS" in out and "agy requested gemini-4-neon-high observed gemini-4-neon-high -> OK" in out
    run(rev, "show", "rv", "--brief")
    assert "review: PASS by agy gemini-4-neon-high (" in capsys.readouterr().out

    monkeypatch.setenv("FAKE_AGY_OBSERVED", "gemini-4-neon-low")
    rec, _ = review(rev, capsys)
    assert rec["reviewer"]["model"] == "gemini-4-neon-low"
    run(rev, "verify", "rv")
    assert "observed gemini-4-neon-low -> MISMATCH" in capsys.readouterr().out

    monkeypatch.setenv("FAKE_AGY_MODES", "quota")
    review(rev, capsys)
    run(rev, "verify", "rv")
    out = capsys.readouterr().out
    assert "claude requested claude-opus-5-5 observed claude-opus-5-5 [Claude fallback: agy quota" in out
    assert out.rstrip().endswith("-> OK")


def test_ready_for_review_next_action_names_coord_review(rev):
    task = rev.load_registry()["tasks"]["rv"]
    assert "coord review" in rev.next_action(rev.load_registry(), task, "exited", {})


# -------------------------------------------------------- tab and guards


def tab_runner(mod, real, inner=None):
    """A fake `herdr` whose `pane run` does what the tab's shell would: run the inner coord, record its exit code."""

    def fake(*args, **kw):
        if args[:2] != ("pane", "run"):
            return real(*args, **kw)
        argv = shlex.split(args[3])
        assert argv[:3] == ["sh", "-c", '"$@"; echo $? > "$0"']
        exit_file, cmd = Path(argv[3]), argv[4:]
        assert cmd[0] == str(mod.TOOL_DIR / "bin" / "coord") and "--inline" in cmd
        rc = (inner or (lambda c: mod.main(c)))(cmd[1:])
        if rc is not None:
            exit_file.write_text(f"{rc}\n")
        return {}

    return fake


def test_review_runs_in_a_herdr_tab_and_waits(rev, capsys, monkeypatch):
    real = rev.herdr
    monkeypatch.setattr(rev.time, "sleep", lambda s: None)
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w1")

    monkeypatch.setattr(rev, "herdr", tab_runner(rev, real))
    capsys.readouterr()
    run(rev, "review", "rv", "--run", "tab1")
    out = capsys.readouterr().out
    assert "running in Herdr tab review-rv" in out and "coord set rv validated" in out
    log = [json.loads(line) for line in Path(os.environ["FAKE_HERDR_STATE"] + ".calls").read_text().splitlines()]
    create = next(c for c in log if c[:2] == ["tab", "create"])
    assert create[create.index("--label") + 1] == "review-rv" and f"COORD_HOME={rev.HOME}" in create
    assert f"COORD_REVIEW_ROOT={rev.tmp / 'review-root'}" in create and f"PATH={os.environ['PATH']}" in create
    assert any(c[:2] == ["tab", "close"] for c in log)  # closed after a finished run


def test_workers_cannot_run_reviews(rev, monkeypatch, capsys):
    monkeypatch.setenv("COORD_ROLE", "worker")
    assert rev.main(["review", "rv", "--inline"]) == 1
    assert "workers may not manage workers" in capsys.readouterr().err
    assert "Bash(coord review *)" in rev.WORKER_DENY


def test_one_review_at_a_time_and_task_without_worktree(rev, capsys):
    with rev.locked(rev.task_dir("rv") / ".review.lock"):
        assert rev.main(["review", "rv", "--inline"]) == 1
    assert "lock busy" in capsys.readouterr().err
    run(rev, "task", "add", "--id", "ro", "--title", "research", "--repo", "r", "--readonly")
    assert rev.main(["review", "ro", "--inline"]) == 1
    assert "has no worktree to review" in capsys.readouterr().err


def test_tab_review_stops_waiting_when_the_command_dies_without_a_result(rev, capsys, monkeypatch):
    monkeypatch.setattr(rev.time, "sleep", lambda s: None)
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w1")
    monkeypatch.setattr(rev, "herdr", tab_runner(rev, rev.herdr, inner=lambda argv: 1))  # dies before done.json
    assert rev.main(["review", "rv", "--run", "dead1"]) == 1
    err = capsys.readouterr().err
    assert "exited (code 1) without a result" in err and "manual fallback" in err
    assert not (rev.task_dir("rv") / "review.json").exists()


def test_tab_review_reports_a_busy_lock_from_the_tab(rev, capsys, monkeypatch):
    monkeypatch.setattr(rev.time, "sleep", lambda s: None)
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w1")

    def busy(argv):  # another review takes the lock between the check and the tab's run
        with rev.locked(rev.task_dir("rv") / ".review.lock"):
            return rev.main(argv)

    monkeypatch.setattr(rev, "herdr", tab_runner(rev, rev.herdr, inner=busy))
    assert rev.main(["review", "rv", "--run", "busy1"]) == 1
    assert "another review of rv is running" in capsys.readouterr().err
    assert json.loads((rev.task_dir("rv") / "review" / "busy1" / "done.json").read_text())["ok"] is False


def test_tab_review_fails_fast_when_locked_and_when_the_tab_is_gone(rev, capsys, monkeypatch):
    monkeypatch.setattr(rev.time, "sleep", lambda s: None)
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w1")
    with rev.locked(rev.task_dir("rv") / ".review.lock"):
        assert rev.main(["review", "rv", "--run", "locked1"]) == 1
    assert "another review of rv is running" in capsys.readouterr().err
    calls_file = Path(os.environ["FAKE_HERDR_STATE"] + ".calls")
    assert not calls_file.exists() or '"tab", "create"' not in calls_file.read_text()  # no tab was opened
    monkeypatch.setattr(rev, "herdr", tab_runner(rev, rev.herdr, inner=lambda argv: None))  # never runs
    monkeypatch.setattr(rev, "pane_exists", lambda pane: False)
    assert rev.main(["review", "rv", "--run", "gone1"]) == 1
    assert "is gone and no result was written" in capsys.readouterr().err


# ------------------------------------------------- dependencies before the sandbox


def commit_uv_project(mod):
    for name, text in (("pyproject.toml", "[project]\nname = 'r'\nversion = '0'\n"), ("uv.lock", "version = 1\n")):
        (mod.wt / name).write_text(text)
    git = ["git", "-C", str(mod.wt), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "add", "pyproject.toml", "uv.lock"], check=True)
    subprocess.run([*git, "commit", "-qm", "uv project"], check=True)


def test_uv_project_is_synced_before_the_sandbox_and_runs_offline(rev, capsys, monkeypatch):
    commit_uv_project(rev)
    monkeypatch.setenv("FAKE_AGY_MODES", "fail")  # both reviewers get the same environment
    before = tree_hash(rev.wt)
    rec, out = review(rev, capsys, "--run", "uv1", "--keep-scratch")
    ws = rev.tmp / "review-root" / "default" / "rv" / "uv1"
    uv = [c for c in calls(rev) if c["tool"] == "uv"]
    assert [(c["args"], c["cwd"]) for c in uv] == [(["sync", "--frozen"], str(ws / "r"))]
    assert (ws / "r" / ".venv").is_dir() and "uv sync --frozen" in out
    for c in calls(rev):
        if c["tool"] in ("agy", "claude"):
            assert c["uv"] == ["1", str(ws / ".uv-cache")]
    prompt = (rev.task_dir("rv") / "review" / "uv1" / "REVIEW.md").read_text()
    assert "`uv sync --frozen` installed the locked dependencies" in prompt and "## Environment" in prompt
    assert "prepared" not in rec["reviewed"][0] and rec["fallback_reason"]
    assert tree_hash(rev.wt) == before


def test_a_failed_sync_is_told_to_the_reviewer_and_the_review_goes_on(rev, capsys, monkeypatch):
    commit_uv_project(rev)
    monkeypatch.setenv("FAKE_UV_FAIL", "1")
    rec, _ = review(rev, capsys, "--run", "uv2")
    prompt = (rev.task_dir("rv") / "review" / "uv2" / "REVIEW.md").read_text()
    assert "`uv sync --frozen` failed (2): error: Failed to download" in prompt
    assert rec["verdict"] == "PASS"
    assert "Failed to download" in (rev.task_dir("rv") / "review" / "uv2" / "prepare-r.log").read_text()


def test_no_uv_project_no_sync(rev, capsys):
    review(rev, capsys, "--run", "uv3")
    assert not [c for c in calls(rev) if c["tool"] == "uv"]
    assert "Environment:" not in (rev.task_dir("rv") / "review" / "uv3" / "REVIEW.md").read_text()
