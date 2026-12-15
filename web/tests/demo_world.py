# ruff: noqa: E501  (sample data: long literal lines read better unwrapped)
"""The design's neutral sample (a fictional settlement service, payments-api, among eight projects) as a fake coord
root, a fake `coord` and fake Herdr panes. Used by demo.py and by tests; nothing real is read or touched.

payments-api: coordinator idle with a long reply; five workers: schema-check at an approval dialog, ledger-export
ready for review (FAIL), reconcile running, event-index ready for review (PASS), audit-retention validated.
Across the workspace seven items need you: two approvals, a failed and a blocked task, three todos.
"""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

from fakes import jl

COORD_SESSIONS = {
    "payments-api": "aaaaaaaa-0000-4000-8000-000000000001",
    "billing-jobs": "aaaaaaaa-0000-4000-8000-000000000002",
    "data-platform": "aaaaaaaa-0000-4000-8000-000000000003",
    "event-router": "aaaaaaaa-0000-4000-8000-000000000004",
    "reporting": "aaaaaaaa-0000-4000-8000-000000000005",
    "web-portal": "aaaaaaaa-0000-4000-8000-000000000006",
}

DEMO_COORD = r"""#!/usr/bin/env python3
# The demo's `coord`: status rows from demo-status.json, todo done appends to todo.jsonl, the rest is logged.
import json, os, sys
from datetime import datetime
from pathlib import Path
args = sys.argv[1:]
root = Path(os.environ["COORD_ROOT"])
proj = os.environ.get("COORD_PROJECT") or ""
with open(os.environ["FAKE_COORD_LOG"], "a") as fh:
    fh.write(json.dumps({"argv": args, "project": proj}) + "\n")
home = root / "projects" / proj
if args[:2] == ["status", "--json"]:
    p = home / "demo-status.json"
    print(p.read_text() if p.exists() else "[]")
elif args[:2] == ["stream", "show"]:
    p = home / "streams" / args[2] / "ledger.md"
    print(p.read_text() if p.exists() else "no such stream")
elif args[:2] == ["todo", "done"]:
    with open(home / "todo.jsonl", "a") as fh:
        fh.write(json.dumps({"op": "done", "id": int(args[2]), "ts": datetime.now().astimezone().isoformat()}) + "\n")
    print("todo #" + args[2] + " done")
elif args[:1] == ["ask"]:
    print("asked " + args[1])
elif args[:2] == ["repo", "add"]:
    print("registered " + args[2] + " (demo: nothing written)")
else:
    print("ok (demo) " + " ".join(args))
"""

DEMO_COORDINATOR = r"""#!/usr/bin/env python3
import json, os, sys
with open(os.environ["FAKE_COORD_LOG"], "a") as fh:
    fh.write(json.dumps({"coordinator": sys.argv[1:]}) + "\n")
print("started the coordinator in a new Herdr workspace (demo)")
"""

REPLY = """## Ledger export migration

Keep **v1 in production** while v2 runs alongside it in staging. The first replay matched all 24,816 entries, \
but a retry duplicated the final row of one batch.

| Phase | Change | Ready when |
|---|---|---|
| Prepare | Add the v2 columns | Both schemas pass validation |
| Backfill | Replay closed batches | No duplicates on retry |
| Compare | Run both exporters | Totals match for two days |
| Cut over | Switch readers to v2 | First batch reconciles |

### Staging checks

Review the schema plan before applying any changes.

```bash
./bin/migrate plan -e staging
```

After the retry fix, verify the last closed batch against v1.

```bash
./bin/exports verify --env staging --batch 1842
```

```sql
SELECT batch_id, count(*) AS rows
FROM ledger_v2
WHERE batch_id = 1842
GROUP BY batch_id;
```

**Rollback.** If the totals diverge, switch readers back to v1 and pause the v2 exporter. Keep the new columns \
until reconciliation is complete.

**Should I start the staging backfill once the retry test passes?**
"""

APPROVAL_SCREEN = (
    "Bash command\n\n  ./bin/migrate plan -e staging\n  Preview the migration plan for staging\n\n"
    "Do you want to proceed?\n❯ 1. Yes\n  2. Yes, and don't ask again for ./bin/migrate commands in ~/work/payments-api\n"
    "  3. No, and tell Claude what to do differently (esc)\n"
)
PARQUET_SCREEN = (
    "Bash command\n\n  python -m importer.parquet --source s3://raw/2026-12 --dry-run\n\n"
    "Do you want to proceed?\n❯ 1. Yes\n  2. No, and tell Claude what to do differently (esc)\n"
)


def _iso(dt: datetime) -> str:
    return dt.astimezone().isoformat(timespec="seconds")


def transcript_rows(now: datetime) -> list[dict]:
    t = lambda m: _iso(now - timedelta(minutes=m))  # noqa: E731
    return [
        {"type": "user", "uuid": "p-u1", "timestamp": t(40), "message": {"content": "Replay the closed batches in staging and compare the counts."}},
        {
            "type": "assistant", "uuid": "p-a1", "requestId": "r1", "timestamp": t(39), "effort": "medium",
            "message": {
                "model": "claude-opus-5-5",
                "content": [
                    {"type": "text", "text": "The staging replay finished. I'll compare the row counts and check the retry path."},
                    {"type": "tool_use", "id": "p-t1", "name": "Bash", "input": {"command": "./bin/exports compare --batch 1842", "description": "Compare the export manifests"}},
                    {"type": "tool_use", "id": "p-t2", "name": "Read", "input": {"file_path": "/home/x/work/payments-api/exports/cursor.sql"}},
                ],
                "usage": {"input_tokens": 10, "cache_read_input_tokens": 189990, "cache_creation_input_tokens": 0},
            },
        },
        {"type": "user", "uuid": "p-r1", "timestamp": t(38), "message": {"content": [{"type": "tool_result", "tool_use_id": "p-t1", "content": "24,816 source entries · 24,816 exported entries"}]}},
        {"type": "user", "uuid": "p-r2", "timestamp": t(38), "message": {"content": [{"type": "tool_result", "tool_use_id": "p-t2", "is_error": True, "content": "File does not exist."}]}},
        # a command the user ran with `!` in Claude Code: the caveat is never shown, the output is text, not HTML
        {"type": "user", "uuid": "p-c1", "timestamp": t(20), "message": {"content": "<local-command-caveat>Caveat: The messages below were generated by the user while running local commands. DO NOT respond to these messages or otherwise consider them in your response unless the user explicitly asks you to.</local-command-caveat>"}},
        {"type": "user", "uuid": "p-b1", "timestamp": t(20), "message": {"content": "<bash-input>git -C exports log --oneline -3</bash-input>"}},
        {"type": "user", "uuid": "p-b2", "timestamp": t(20), "message": {"content": "<bash-stdout>" + "\n".join(f"{n:07x} export: step {n} <b>not bold</b> <script>window.__pwned=1</script>" for n in range(60, 0, -1)) + "</bash-stdout><bash-stderr>warning: 2 commits not pushed</bash-stderr>"}},
        {"type": "user", "uuid": "p-u2", "timestamp": t(12), "message": {"content": "How do we move ledger exports to v2 without interrupting daily settlements?"}},
        {
            "type": "assistant", "uuid": "p-a2", "requestId": "r2", "timestamp": t(11), "effort": "medium",
            "message": {
                "model": "claude-opus-5-5",
                "content": [{"type": "text", "text": REPLY}],
                "usage": {"input_tokens": 10, "cache_read_input_tokens": 189990, "cache_creation_input_tokens": 0},
            },
        },
    ]  # fmt: skip


def _status(task, pane, model, effort, ctx, state, live, headline="-"):
    return {"task": task, "stream": "export-migration", "repos": "payments-api", "worker": f"w@{pane}", "model": model,
            "effort": effort, "ctx": ctx, "state": state, "live": live, "report": state, "next": "-", "headline": headline}  # fmt: skip


def make_demo_world(tmp: Path, setenv) -> dict:
    """Write the sample under tmp; returns {root, claude, bindir, panes, screens, transcript, log}."""
    now = datetime.now().astimezone()
    ago = lambda m: _iso(now - timedelta(minutes=m))  # noqa: E731
    root = tmp / "coord"
    pdir = root / "projects"
    claude = tmp / "claude" / "projects" / "-home-x-coord"
    claude.mkdir(parents=True)
    repos_dir = tmp / "work"

    # a real git worktree for ledger-export, so its Diff opens
    repo = repos_dir / "payments-api"
    (repo / "exports").mkdir(parents=True)
    sql = repo / "exports" / "cursor.sql"
    sql.write_text("-- export cursor\nSELECT *\nFROM ledger\nWHERE sequence >= :cursor\nORDER BY sequence;\n")
    git = ["git", "-C", str(repo), "-c", "user.name=demo", "-c", "user.email=demo@example.invalid"]
    subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "base"], check=True)
    base = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    sql.write_text("-- export cursor\nSELECT *\nFROM ledger\nWHERE sequence > :cursor\nORDER BY sequence;\n")

    repos = {
        "audit-log": ("repo", ["go.sum"]),
        "billing-core": ("monorepo", ["events/schema.json", "api/go.sum", "worker/go.sum"]),
        "data-models": ("monorepo", ["python/uv.lock", "sql/manifest.yml"]),
        "event-router": ("repo", ["go.sum"]),
        "ops-console": ("repo", ["package-lock.json"]),
        "payments-api": ("repo", ["uv.lock", "migrations/"]),
        "reporting": ("repo", ["uv.lock"]),
        "schema-tools": ("repo", []),
        "web-portal": ("monorepo", ["pnpm-lock.yaml", "packages/ui/tokens.json"]),
    }
    pdir.mkdir(parents=True)
    (pdir / "repos.json").write_text(json.dumps({"version": 1, "repos": {
        n: {"name": n, "path": str(repos_dir / n), "kind": k, "shared_paths": s} for n, (k, s) in repos.items()}}))  # fmt: skip

    panes: dict[str, dict] = {}
    screens: dict[str, str] = {}

    def pane(pid, status):
        panes[pid] = {"pane_id": pid, "agent": "claude" if status else None, "agent_status": status, "revision": 1}
        return pid

    projects = {
        "audit-log": ("Audit trail storage", ["audit-log"], None),
        "billing-jobs": ("Nightly billing batches", ["billing-core"], "idle"),
        "data-platform": ("Warehouse loaders and models", ["data-models"], "working"),
        "event-router": ("Event fan-out service", ["event-router"], "idle"),
        "ops-console": ("Internal operations console", ["ops-console"], None),
        "payments-api": ("Settlement processing", ["payments-api"], "idle"),
        "reporting": ("Finance reports", ["reporting"], "idle"),
        "web-portal": ("Customer portal", ["web-portal"], "working"),
    }
    regs: dict[str, dict] = {}
    for i, (name, (desc, writes, cstatus)) in enumerate(projects.items()):
        home = pdir / name
        home.mkdir()
        (home / "project.json").write_text(json.dumps({"name": name, "writes": writes, "description": desc}))
        coord = {}
        if name in COORD_SESSIONS:
            coord = {
                "session_id": COORD_SESSIONS[name],
                "pane_id": pane(f"w{i}:p0", cstatus) if cstatus else f"w{i}:p0",
            }
        regs[name] = {"coordinator": coord, "tasks": {}}

    def task(project, tid, title, state, pane_id=None, status=None, minutes=None, **extra):
        worker = {}
        if pane_id:
            worker = {"pane_id": pane(pane_id, status) if status is not None else pane_id}
            if minutes is not None:
                worker["launched"] = ago(minutes)
        regs[project]["tasks"][tid] = {
            "title": title,
            "state": state,
            "worker": worker,
            "stream": "export-migration",
            **extra,
        }

    # payments-api: the five workers of the sample
    def wt(tid: str) -> list[dict]:
        return [
            {
                "repo": "payments-api",
                "mode": "edit",
                "worktree": str(repo),
                "branch": f"coord/{tid}",
                "base_commit": base,
            }
        ]

    task("payments-api", "schema-check", "Check the staging schema", "running", "w5:p1", "blocked", 18)
    task(
        "payments-api",
        "ledger-export",
        "Export settlement batches",
        "ready_for_review",
        "w5:p2",
        "idle",
        72,
        worktrees=wt("ledger-export"),
    )
    task("payments-api", "reconcile", "Compare settlement totals", "running", "w5:p3", "working", 28)
    task(
        "payments-api",
        "event-index",
        "Index payment events",
        "ready_for_review",
        "w5:p4",
        "idle",
        46,
        worktrees=wt("event-index"),
    )
    task(
        "payments-api",
        "audit-retention",
        "Archive old audit records",
        "validated",
        "w5:p5",
        "idle",
        135,
        model="claude-opus-5-5",
        effort="medium",
        updated=ago(20),
    )
    screens["w5:p1"] = APPROVAL_SCREEN
    pay = pdir / "payments-api"
    (pay / "demo-status.json").write_text(json.dumps([
        _status("schema-check", "w5:p1", "opus-5-5 ✓", "medium ✓", "120k/1M 12%", "running", "blocked"),
        _status("ledger-export", "w5:p2", "opus-5-5 ✓", "medium ✓", "270k/1M 27%", "ready_for_review", "idle",
                "Retry after reconnect duplicated the last row; 17 of 18 checks passed"),
        _status("reconcile", "w5:p3", "opus-5-5 ✓", "medium ✓", "180k/1M 18%", "running", "working",
                "Verifying closed batches in staging"),
        _status("event-index", "w5:p4", "sonnet-5-5 ✓", "medium ✓", "320k/1M 32%", "ready_for_review", "idle",
                "All 42 checks passed; lookups stay under 80 ms"),
    ]))  # fmt: skip
    files = {
        "ledger-export": {"result.md": "# Result: ledger-export\n\n17 of 18 checks passed. A full staging replay exported **24,816** entries.\n\n- Branch: `coord/ledger-export`\n- Changed: `exports/cursor.sql`\n\n## Next step\n\nResume from the next uncommitted sequence and repeat the reconnect test.\n",
                          "review.md": "# Review: FAIL\n\n## Finding\n\nOne duplicate row after a reconnect: the export retries the last committed entry.\n\n## Checks\n\n17 of 18 checks passed.\n",
                          "review.json": json.dumps({"verdict": "FAIL"})},
        "event-index": {"result.md": "# Result: event-index\n\nAll 42 checks passed. The index covers all four query shapes.\n",
                        "review.md": "# Review: PASS\n\nAll acceptance criteria met.\n", "review.json": json.dumps({"verdict": "PASS"})},
        "audit-retention": {"result.md": "# Result: audit-retention\n\nAll 12 retention tests passed.\n", "review.md": "# Review: PASS\n",
                            "review.json": json.dumps({"verdict": "PASS"}), "status.json": json.dumps({"headline": "All 12 retention tests passed; the 90-day window is applied"})},
    }  # fmt: skip
    for tid, fs in files.items():
        d = pay / "tasks" / tid
        d.mkdir(parents=True)
        for fname, text in fs.items():
            (d / fname).write_text(text)
    for sname, ledger in {
        "export-migration": "# Ledger: export-migration\n\n## State\n\nThe v2 exporter is running in staging. Production still uses v1.\n\n## Next\n\nFix the retry cursor and replay the last closed batch.\n\n## Decisions\n\n- Keep both exporters available through the cutover. (source: user, 2026-12-10)\n- Replay closed batches only; open batches wait for the cutover.\n\n## Facts\n\n- A full staging replay exported 24,816 entries (source: ledger-export result.md)\n- The retry duplicates the last row of a batch (source: review FAIL by agy)\n\n## Log\n\n" + "".join(f"- 2026-12-{d:02d} day {d}: export check {d}\n" for d in range(1, 15)) + "- 2026-12-14 14:32 ledger-export submitted for review\n- 2026-12-14 14:40 review FAIL: the retry duplicates the last row\n",
        "reconciliation": "# Ledger: reconciliation\n\n## State\n\nDaily settlement totals agree across both versions.\n\n## Next\n\nCompare the next two daily exports.\n\n## Decisions\n\n- Check row counts and amounts before switching readers.\n",
    }.items():  # fmt: skip
        (pay / "streams" / sname).mkdir(parents=True)
        (pay / "streams" / sname / "ledger.md").write_text(ledger)
    (pay / "events.jsonl").write_text(jl(
        {"ts": ago(31), "source": "coord", "kind": "state", "task": "audit-retention", "text": "-> validated"},
        {"ts": ago(26), "source": "coord", "kind": "task_added", "task": "reconcile", "text": "Compare settlement totals"},
        {"ts": ago(26), "source": "watcher", "kind": "observe", "task": "reconcile", "text": "None -> working"},
        {"ts": ago(25), "source": "watcher", "kind": "running", "task": "reconcile", "text": "running: started comparing closed batches"},
        {"ts": ago(14), "source": "coord", "kind": "review", "task": "event-index", "text": "PASS by agy"},
        {"ts": ago(6), "source": "watcher", "kind": "ready_for_review", "task": "ledger-export", "text": "ready_for_review: export of closed batches; retry test included"},
        {"ts": ago(4), "source": "coord", "kind": "review", "task": "ledger-export", "text": "FAIL by agy: the retry duplicates the last row"},
        {"ts": ago(2), "source": "watcher", "kind": "blocked_dialog", "task": "schema-check", "text": "worker is at an approval/question dialog"},
    ))  # fmt: skip

    # the rest of the workspace
    task("billing-jobs", "daily-rollup", "Roll up daily charges", "failed", "w1:p1", None)
    (pdir / "billing-jobs" / "tasks" / "daily-rollup").mkdir(parents=True)
    (pdir / "billing-jobs" / "tasks" / "daily-rollup" / "status.json").write_text(
        json.dumps({"headline": "The tax fixture for the daily rollup is missing"})
    )
    task("billing-jobs", "invoice-pdf", "Render invoice PDFs", "running", "w1:p2", "working", 33)
    (pdir / "billing-jobs" / "todo.jsonl").write_text(jl(
        {"op": "add", "id": 16, "ts": ago(50), "task": "daily-rollup", "stream": "rollups", "text": "Check the tax fixture", "cmd": "./bin/billing verify --fixture tax", "where": "laptop"}))  # fmt: skip
    task("data-platform", "parquet-import", "Import December parquet files", "running", "w2:p1", "blocked", 9)
    task("data-platform", "dbt-models", "Rebuild the revenue models", "running", "w2:p2", "working", 51)
    task("data-platform", "freshness", "Add freshness checks", "running", "w2:p3", "working", 14)
    screens["w2:p1"] = PARQUET_SCREEN
    task("event-router", "retry-policy", "Tune the retry policy", "ready_for_review", "w3:p1", "idle", 64)
    task("reporting", "monthly-summary", "Build the monthly summary", "blocked", "w4:p1", "idle", 80)
    (pdir / "reporting" / "tasks" / "monthly-summary").mkdir(parents=True)
    (pdir / "reporting" / "tasks" / "monthly-summary" / "status.json").write_text(
        json.dumps({"headline": "Which date range and column order should the report use?"})
    )
    (pdir / "reporting" / "todo.jsonl").write_text(jl(
        {"op": "add", "id": 7, "ts": ago(90), "stream": "reports", "text": "Review the column order", "where": "here"},
        {"op": "add", "id": 9, "ts": ago(70), "stream": "reports", "text": "Confirm the date range"}))  # fmt: skip
    task("web-portal", "login-copy", "Update the sign-in copy", "running", "w6:p1", "working", 22)
    task("web-portal", "a11y-audit", "Audit focus order", "running", "w6:p2", "working", 41)
    for name, reg in regs.items():
        (pdir / name / "registry.json").write_text(json.dumps(reg))
        status = [_status(t, (v.get("worker") or {}).get("pane_id", "-"), "sonnet-5-5 ✓", "medium ✓", "90k/1M 9%", v["state"],
                          (panes.get((v.get("worker") or {}).get("pane_id")) or {}).get("agent_status") or "-")
                  for t, v in reg["tasks"].items() if v["state"] not in ("validated", "failed")]  # fmt: skip
        if name != "payments-api":
            (pdir / name / "demo-status.json").write_text(json.dumps(status))

    transcript = claude / f"{COORD_SESSIONS['payments-api']}.jsonl"
    transcript.write_text(jl(*transcript_rows(now)))
    for name, sid in COORD_SESSIONS.items():
        if name != "payments-api":
            (claude / f"{sid}.jsonl").write_text(jl(
                {"type": "user", "uuid": f"{name}-u", "message": {"content": f"What is the state of {name}?"}},
                {"type": "assistant", "uuid": f"{name}-a", "requestId": "r", "effort": "medium", "message": {
                    "model": "claude-sonnet-5-5", "content": [{"type": "text", "text": f"**{name}** is on track. Nothing else needs you."}],
                    "usage": {"input_tokens": 10, "cache_read_input_tokens": 60000, "cache_creation_input_tokens": 0}}}))  # fmt: skip

    bindir = tmp / "bin"
    bindir.mkdir()
    (bindir / "coord").write_text(DEMO_COORD)
    (bindir / "coord-coordinator").write_text(DEMO_COORDINATOR)
    for f in bindir.iterdir():
        f.chmod(0o755)
    log = tmp / "coord.log"
    setenv("FAKE_COORD_LOG", str(log))
    return {"root": root, "claude": claude.parent, "bindir": bindir, "panes": panes, "screens": screens,
            "transcript": transcript, "log": log}  # fmt: skip
