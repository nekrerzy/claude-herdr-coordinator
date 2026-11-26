# coord: a coordinator and Claude Code workers over Herdr

One Claude Code session (the **coordinator**) is your main conversation. It plans the work, splits it into
bounded tasks, and runs each task in its own Claude Code **worker**, in a Herdr pane, on its own git worktree
and branch. It then reviews each worker's diff and evidence and reports back to you. `coord` is the small
stdlib-Python CLI that does the bookkeeping.

This repository holds **only the toolkit**: the CLI, the prompts, the docs, the installer. Your repositories,
repo notes, tasks, results and memory stay on your machine and never go into this repo.

## The model

- **Coordinator**: started with `coord-coordinator` in a Herdr pane (Opus 5.5, medium effort, advisor off).
  It follows `prompts/coordinator.md`, which `CLAUDE.md` includes. It is the only agent that starts or
  stops workers.
- **Workers**: up to `max_active_workers` (default 10) interactive Claude Code sessions, each in a Herdr tab of its
  own named after the task (the `coord-workers` tab keeps the watcher log). Each one gets a rendered brief plus
  `prompts/worker.md`, its own worktree, port range and TMPDIR.
  It reports through `coord report`.
- **Tiers** (`policy.json`): routine = Sonnet 5.5 / medium, complex = Opus 5.5 / high,
  exceptional = Fable 5.2 / high. The coordinator picks a tier per task. `coord verify` checks the model
  and effort the worker actually ran on against its transcript, and reports `FALLBACK (<model>)` when Claude
  Code's safety classifier moved a flagged request to another model.
- **Watcher and inbox**: `coord watch` is a deterministic daemon. It follows Herdr events and worker
  reports and appends notifications to `inbox.jsonl`. A background `coord inbox --wait --actionable` in the
  coordinator session wakes it up only for events that need action (a final, blocked or failed report, a
  dialog, an exit, an idle turn without a report). Progress reports are logged but do not wake it. Nobody
  polls the workers.
- **Short reports and the todo list**: a worker's final report carries a one-line `--headline`, the
  actions only you can take (`--needs-user`) and evidence `--link`s. The coordinator reads them with
  `coord show <task> --brief`, has a sub-agent review the diff and re-run the validation, and puts every
  hand-off to you on a numbered `coord todo` list that the `/workers` pane and the status line show.
- **Session hooks** (`plugins/coord-hooks`): at session start, on resume and after every compaction they tell the
  coordinator its role, start the watcher if it stopped and say whether the wake-up is armed; at the end of a turn
  they ask a worker for a missing report and the coordinator for a missing wake-up.
- **coord-ui mod** (`plugins/coord-ui`): loaded into the coordinator and every worker; it blocks pushes, `gh`, `az`, live Terraform, AKS, AI commit trailers and discarding uncommitted work, and gives the coordinator a `/workers` pane and a status line.

`docs/OPERATING.md` is the command reference.

Every gate in coord (what wakes the coordinator, what a report must carry, what becomes a todo) works on
enumerated, typed fields that `bin/coord` validates (event kinds, report states, length-capped report
fields), never on matching words in free text or Markdown headings. Unknown event kinds wake the coordinator
rather than being dropped.

## Prerequisites

| Tool | Minimum | Why |
|---|---|---|
| Linux or macOS | | Linux is tested. macOS should work (stdlib only, no `/proc` dependency) but is untested |
| Python | 3.12, as `python3` on PATH | runs `bin/coord` (stdlib only) |
| git | 2.28 | worktrees, `git init -b` |
| Herdr (`herdr`) | 0.9.1 | panes, agent control, event stream |
| Claude Code `claude` | 2.1.321 | coordinator and workers, logged in (Fable 5.2 needs 2.1.321) |
| uv | any recent | only to run the tests (`uv run pytest`) |

The minimums are the oldest versions this toolkit was verified with. Older versions may work, but the
installer refuses them.

## Install

```bash
git clone <this repo> ~/src/coord && cd ~/src/coord
scripts/install.sh --dry-run     # show what would happen
scripts/install.sh               # check prerequisites, link coord + coord-coordinator into ~/.local/bin,
                                 # create ~/.local/share/coord with a default policy.json
coord doctor                     # read-only health check
```

The installer is idempotent. It never overwrites `policy.json` or `registry.json`, and it refuses to replace
a `coord` link that points to another clone unless you pass `--force`. Other options are `--bin-dir DIR` and
`--no-sync` (skips `uv sync`). `scripts/install.sh --uninstall` removes only the links that point to this
clone and never touches your state.

## First run

1. Start Herdr (`herdr`) and open a pane.
2. In that pane, run `coord-coordinator`. The first time, Claude Code asks you to trust the toolkit folder.
   Resume it later with `coord-coordinator --resume <session>` (not a bare `claude --resume`): the launcher is
   what loads the coordinator prompt, the guardrails and the session hooks.
3. Talk to the coordinator. To try it on throwaway repos first, run `scripts/demo-setup.sh`, then start the
   coordinator with `COORD_HOME=~/.local/share/coord-demo coord-coordinator`. The demo repos go in
   `~/coord-demo` (override with `COORD_DEMO_DIR`).

## Your repositories and state

Each person registers their own repositories and keeps their own state:

```bash
coord repo add api ~/src/api                       # lockfiles become shared paths; CLAUDE.md/AGENTS.md recorded
coord repo add mono ~/src/mono --kind monorepo --shared packages/contracts
```

- **State** lives in `$COORD_HOME` (default `~/.local/share/coord`): the registry, policy, tasks, briefs,
  results, events and inbox.
- **Repo notes** are extra per-repo rules for workers, such as "this repo's cloud is only reachable from
  another machine". Keep them in `$COORD_HOME/repo-notes/` and attach them with
  `coord repo add <name> <path> --instructions $COORD_HOME/repo-notes/<name>.md`.
  `examples/repo-notes.example.md` shows the format. A `repo-notes/` folder in the toolkit clone is
  gitignored, so stray notes there are never committed.
- **Worktrees** go in `$COORD_HOME/worktrees/<repo>/<task>` by default. Set `worktree_root` in
  `policy.json`, or `COORD_WORKTREE_ROOT`, to put them elsewhere.
- **Coordinator memory**: Claude Code's auto-memory for the coordinator lives in
  `~/.claude/projects/<clone path with / replaced by ->/memory/`. It is personal and tied to where you
  cloned the toolkit. Cloning to a different path starts with an empty memory.

## Workstreams

A workstream is one project you track over time (for example `map` or `bap-registry`). Each has a **ledger**, `$COORD_HOME/streams/<name>/ledger.md`: the durable source of truth for that project, so the coordinator never depends on conversation memory. Sections, in order: `## Next`, `## State`, `## Decisions`, `## Facts`, `## Log`.

```bash
coord stream add map --repo api --repo web --description "the map project"   # never overwrites
coord stream note map --section next --text "ship the tile cache"            # next/state replace the section
coord stream note map --section decisions --text "use Postgres"               # decisions/facts/log append a dated bullet
coord stream note map --section facts --text "p95 is 120ms" --source "load test 2026-11-01"
coord stream list                     # name, repos, ledger date, open todos, active tasks, first line of Next
coord stream show map [--ledger-only] # the ledger, then its tasks and open todos
coord task add ... --stream map       # also: coord todo add --stream map [--task ...]
coord status --stream map             # also: coord todo list --stream map
```

Facts need a source: `--source` is required for `facts`, so every fact says where it came from. A todo without `--stream` inherits its task's stream; unknown stream names are errors; tasks and todos without a stream keep working.

A stream can have a **lead**: a persistent Claude session (`lead-<name>`, in a Herdr tab of its own) that owns the project's context and workers. You keep talking to the coordinator; it routes project questions to the lead with `SendMessage` and relays the answer verbatim.

```bash
coord stream open map            # start or resume the lead (Opus 5.5 / medium by default; --model, --effort, --fresh)
coord stream answers map         # the lead's last end-of-turn message, verbatim
coord stream close map           # stop it; the session is kept for the next open
```

Before the first lead, write `$COORD_HOME/lead-rules.md`: your standing rules, which every lead reads at start (a lead stops if the file is missing). The first `open` of each stream stops at the folder-trust dialog for `$COORD_HOME/streams/<name>/`: answer it in the `lead-<name>` tab, then run `coord stream open <name>` again. Leads load `plugins/coord-lead` (the `lead-protocol` skill and a `Stop` hook writing `answers.jsonl`); `coord stream open` passes the plugin again on every resume. With Herdr 0.9.1, coord types into a lead's pane only the kickoff, because that version can misread a dialog in a named session as idle. See `docs/OPERATING.md` (Stream leads).

## Board

`coord board` is a read-only kanban you keep open in a Herdr pane: **Needs you** (open todos, one card per task or stream; blocked tasks; failed tasks; leads whose startup is blocked), **Working**, **Review**, **Done** (validated in the last 24h), **Idle** (live leads with no running task, and idle or exited workers, marked `? idle_no_report` / `✗ exited`: not success). Each card shows stream, task or `lead-<stream>`, headline, model/effort, last seen and context %.

```bash
coord board [--stream S] [--all] [--once]   # --all: Done older than 24h too and no 8-card column cap; --once: print one frame and exit
coord board --pane                          # open it in a non-focused Herdr tab labelled `board` (once)
```

Keys: `q` quit, `s` cycle the stream filter, `a` toggle all/24h Done, `r` redraw, arrows scroll. It redraws when `registry.json`, `inbox.jsonl`, `todo.jsonl` or a `stream.json` changes, and at least every 15s. Below 100 columns the columns stack; without a TTY it prints one plain frame. It never changes state, sends prompts or answers dialogs.

## Claude Code settings it relies on

Required:
- Claude Code installed and logged in, with access to the models in your `policy.json`. On some plans, Fable
  needs a one-time usage-credit consent (`/model fable` in any session). Until you give it, a Fable worker
  stops at startup.
- **Folder trust**: Claude Code asks once per repository, and worktrees inherit the main repo's trust. A
  worker in a repo you have not trusted yet stops at the dialog. The watcher notifies you, you accept it in
  the worker pane, and then you run `coord kick <task>`. coord never answers dialogs.
- **Task folder trust**: run `claude` once in `$COORD_HOME/tasks` and accept the trust dialog. Each worker gets
  its task folder with `--add-dir`, and without that trust every launch stops at "Adding a new directory".
  `coord doctor` warns when it is missing.

Set by coord, no global setting needed:
- Model and effort: workers get `--model`, `--effort` and `CLAUDE_CODE_EFFORT_LEVEL`. The coordinator gets
  `--effort` only, so `/effort` still works.
- Advisor off: `CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1` while `policy.json` has `"advisor": "disabled"`.
- The worker deny list (`--disallowedTools`): workers cannot run coordinator-only `coord` commands or
  `herdr`. This is a Claude permission rule, not an OS sandbox.
- A per-task permission mode: `coord task add --permission-mode acceptEdits|auto|...`, or
  `default_permission_mode` in `policy.json`.

Preferences, not required:
- How often workers stop at permission prompts depends on your Claude Code permission settings
  (`permissions.allow` rules or a default mode such as auto). Every prompt shows up as a `blocked_dialog`
  notification that you answer. The toolkit author's preference is auto mode.
- Leave your global `modelSettings` alone. coord passes model and effort explicitly.

## Sharing with teammates

Share this repository. Each teammate clones it, runs `scripts/install.sh`, registers their own repos, and
writes their own repo notes. Never share:
- `$COORD_HOME` (registry, policy, tasks, briefs, results, runbooks, inbox);
- your repo notes;
- your coordinator memory (`~/.claude/projects/.../memory`).

Organisation-specific rules belong in each team's own repos (their `CLAUDE.md` or `AGENTS.md`, which coord
adds to briefs automatically) or in personal repo notes, not in this toolkit.

## Moving to a new machine

Install as above, then run `coord repo add` for each repository you clone there. If you want your old policy,
copy `policy.json` across. Task history is local and does not need to move. Finish or cancel the open tasks
first.

## Upgrading from an in-repo `repo-notes/` layout

Earlier versions kept repo notes in `repo-notes/` inside the toolkit. Before you pull this version (the
pull deletes them), copy them out:

```bash
mkdir -p ~/.local/share/coord/repo-notes && cp repo-notes/*.md ~/.local/share/coord/repo-notes/
```

Briefs then fall back to `$COORD_HOME/repo-notes/<file>` whenever a registered `.../repo-notes/<file>` path
is missing, and the next `coord resume` rewrites those registry paths.

## Configuration

| Setting | Where | Default |
|---|---|---|
| State directory | `COORD_HOME` | `~/.local/share/coord` |
| Worktree root | `COORD_WORKTREE_ROOT`, or `worktree_root` in `policy.json` | `$COORD_HOME/worktrees` |
| Worker cap, tiers, ports, watcher timing | `policy.json` | see `DEFAULT_POLICY` in `bin/coord` |
| Herdr binary and socket | `HERDR_BIN_PATH`, `HERDR_SOCKET_PATH` | `herdr`, `~/.config/herdr/herdr.sock` |
| Claude config dir (transcripts) | `CLAUDE_CONFIG_DIR` | `~/.claude` |

## Development

```bash
uv run pytest -q
uv run ruff check && uv run ruff format --check
claude plugin validate plugins/coord-ui && claude plugin test plugins/coord-ui
claude plugin validate plugins/coord-hooks
```

## License

No license: this is a private repository. Add one before making it public.
