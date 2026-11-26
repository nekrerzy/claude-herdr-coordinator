# Operating guide: Herdr coordinator + Claude workers

Toolkit: wherever you cloned it; `scripts/install.sh` links `coord` and `coord-coordinator` into `~/.local/bin` (see `README.md`).
State: `~/.local/share/coord` (override with `COORD_HOME`; the demo uses `~/.local/share/coord-demo`).
Health check: `coord doctor` (read-only: prerequisites, links, policy, registered repos, watcher, Herdr socket).

## Start the coordinator (Opus 5.5, medium effort)
In a Herdr pane (`HERDR_ENV=1`):
```bash
coord-coordinator                 # claude --model claude-opus-5-5 --effort medium, advisor disabled
coord-coordinator --resume <id>   # resume a previous coordinator session (or --continue)
```
The launcher uses `--effort` (session-scoped) and never edits your global `modelSettings`. To raise effort temporarily: `/effort`, pick `high`, press `s` (this session only); return to medium the same way.
If you are not in Herdr: open a terminal, run `herdr`, then run `coord-coordinator` in that pane.

The launcher loads `prompts/coordinator.md` (through `CLAUDE.md`), the guardrails (`plugins/coord-ui`) and the session hooks (`plugins/coord-hooks`). At start, on resume and after every compaction the hooks re-register the session, start the watcher if it is stopped, and tell the coordinator whether its wake-up (`coord inbox --wait --actionable`, a background task) is armed. You just talk to it.
Always resume the coordinator with `coord-coordinator --resume <id>`. A session resumed any other way (a bare `claude --resume`, or from another folder) has none of the three, and after its next compaction it no longer knows it is the coordinator. `coord status` shows the model, effort and advisor the session really runs with.

## Register repositories and plan work
```bash
coord repo add api ~/src/api                             # lockfiles become shared paths; CLAUDE.md/AGENTS.md recorded
coord repo add mono ~/src/mono --kind monorepo --shared packages/contracts
coord repo add infra ~/src/infra --instructions $COORD_HOME/repo-notes/infra.md   # personal repo notes
coord initiative add rename --title "..." --repos api web --order api,web --interface "GET /u returns display_name"
coord task add --title "..." --repo mono --paths packages/a --objective "..." \
  --accept "..." --validate "pytest packages/a"          # routine tier by default
coord task add ... --ownership "minimal diff; the user owns this code"   # optional brief line (or "you own this module; restructure as needed")
coord task add --title "..." --repo api --tier complex --initiative rename ...
coord task add --title "..." --repo web --repo api:read --depends-on t003 ...
coord task add --title "survey X" --repo api --readonly  # research; shares the checkout
coord launch <task> [--dry-run]                           # worktree + pane + worker + kickoff
```
Repo notes (extra per-repo rules such as access limits) are personal: keep them in `$COORD_HOME/repo-notes/`, never in the toolkit repo; `examples/repo-notes.example.md` shows the format.
`launch` refuses: a duplicate live worker, unmet dependencies, more than `max_active_workers` (default 10) live workers (the error names the finished idle ones; a closed worker holds no slot), paths that overlap a task still `running` or `blocked` in the same repo (`--allow-overlap` overrides), or calls from a worker. An overlap with a task that is `ready_for_review` is printed as a note about merge order, not refused: each task has its own worktree and branch.

## Status and inspection
```bash
coord status [--all|--json]   # task, repos, worker@pane, model/effort (✓ = verified from transcript), state, live, report, next
coord show <task>             # brief/progress/result, commits + diffstat per worktree, events, token usage
coord peek <task>             # the worker's terminal
coord verify [task]           # requested vs actual model/effort/advisor, recorded vs Herdr session id; OK, MISMATCH, UNVERIFIED or FALLBACK (<model>) after a safety-classifier fallback
coord show <task> --brief     # review digest: state, live, verified model, headline, needs-you items, links,
                              # commits, one diffstat line per worktree (no result.md, progress or events)
coord inbox [--all]           # all unread notifications (marks them read)
coord inbox --wait --actionable   # what the coordinator keeps armed in the background (see below)
coord todo list [--all|--json]    # the user's numbered "needs you" list, commands ready to copy
```
States: `planned → running ⇄ blocked → ready_for_review → validated`, plus `failed`, `cancelled`. Only the coordinator sets `validated`: `coord set <t> validated --evidence "..."` (the state is positional; `--state` still works). `validated` and `cancelled` also close the task's worker, which frees its slot (`--keep-open` leaves it running); the session stays resumable. Idle or exited is never success. A `ready_for_review` task stays on `coord status` until it gets a verdict, and its NEXT column says how many days it has waited.

## Worker reports, wake-ups and the todo list
Workers report with typed fields, validated by `coord report`:
```bash
coord report --state running --summary "tests for X pass"            # log only; one per major step
coord report --state blocked --headline "Use API v1 or v2?"          # --headline required for blocked
coord report --state ready_for_review --headline "X done; 3 commits, tests green" \
  --needs-user "git -C ~/src/api push origin coord/t004-x" --link docs/x.md   # repeatable, max 10 each
coord report --state failed --headline "..."                          # --headline required for failed
```
`--headline`: one line, at most 160 characters. `--needs-user` and `--link`: at most 400 characters each. `--summary` defaults to the headline. They are stored in `tasks/<id>/status.json` (`headline`, `needs_user`, `links`); older `status.json` files without them still load. `result.md` stays the full record.

Wake profile: `coord inbox --wait` takes `--kinds k1,k2` (validated against the known kinds `running, blocked, ready_for_review, failed, blocked_dialog, exited, idle_no_report`; anything else is an argparse error) or `--actionable` (every known kind except `running`: `blocked, ready_for_review, failed, blocked_dialog, exited, idle_no_report`). It returns only when a matching entry is unread and prints only matching entries. The read cursor then moves to the newest entry printed, so entries of other kinds older than it (in practice `running` progress reports) are marked read without being printed; the output ends with `(+N entries of other kinds marked read; ...)`. They stay in `inbox.jsonl`: `coord inbox --all` shows them. Unread entries of a task that is already `validated` or `cancelled` are left out of every unread listing and count, and a wake prints one line per task, its newest entry, with `(+N earlier)` when older ones were superseded. `--batch` (default 30 s) is how long a wake collects a burst after the first entry. Other-kind entries newer than the last one printed stay unread until the next wake or a plain `coord inbox`. An entry whose kind is not in the known list always matches (fail open) and is printed as `(unknown kind)`. `coord status` shows the unread count and how many are actionable.

The todo list (`$COORD_HOME/todo.jsonl`, append-only `add`/`done` events under `todo.lock`, ids never reused) holds every action only the user can take:
```bash
coord todo add --task <id> --text "Push the branch" --cmd "git -C ~/src/api push origin coord/t004-x" --where laptop
coord todo list [--all] [--json]   # open items, numbered; commands printed on their own lines
coord todo done <n> [<n> ...]        # or: coord todo done --task <id>  (every open item of that task)
```
Each `--needs-user` of a worker report becomes a todo at report time (source `report:<seq>`), so it shows up in the Workers pane before the coordinator reviews. An open item with the same (task, text) is not added twice; once done, a later report can add it again. `todo add` and `todo done` are coordinator-only. `coord status` prints the open-todo count.

No text gates: every filter here (wake kinds, required headline, todo creation) works on enumerated, typed fields that `bin/coord` validates, never on words in free text or Markdown headings. The coordinator's review of the actual work runs in a sub-agent that reads `result.md`, the diff and re-runs the validation commands, and returns a verdict, at most 5 lines, and the commands with their exit codes (see `prompts/coordinator.md`).

## Workstreams
A workstream is a project tracked over time. Its ledger (`$COORD_HOME/streams/<name>/ledger.md`, sections `Next`, `State`, `Decisions`, `Facts`, `Log`) is the durable record; `stream.json` holds name, description, repos, created and `lead` (see Stream leads).
```bash
coord stream add <name> --repo <repo> [--repo ...] [--description "..."]   # name [a-z][a-z0-9-], max 27 chars (the lead's Herdr agent name lead-<name> must fit in 32); repos registered; never overwrites (an identical re-add is an error too)
coord stream note <name> --section next|state|decisions|facts|log --text "..." [--source "..."]
coord stream list | coord stream show <name> [--ledger-only]
coord task add ... --stream <name>; coord todo add --stream <name> [--task <id>]
coord status --stream <name>; coord todo list --stream <name>   # todo list prefixes [stream]
```
`next` and `state` replace their section; `decisions`, `facts` and `log` append `- YYYY-MM-DD <text> (source: <source>)`. `facts` refuse a missing `--source`. Writes take a per-stream lock and are atomic. `stream add` and `stream note` are coordinator-only. A todo with no `--stream` inherits its task's stream (including `--needs-user` items from worker reports).

### Stream leads
A lead is a persistent Claude session that owns one stream's context and workers. The user still talks only to the coordinator, which routes project questions to the lead with Claude Code's `SendMessage` (`notify_when_idle: true`) and relays the reply verbatim, tagged `[<name>]`.
```bash
coord stream open <name> [--model M] [--effort E] [--fresh]   # default: policy tier "lead" (Opus 5.5 / medium)
coord stream close <name> [--force]                           # stops it and closes its tab; the session id is kept
coord stream answers <name> [--last N]                        # the lead's last N end-of-turn messages, verbatim
coord inbox --wait --actionable --stream <name>               # the lead's wake-up (its own cursor)
coord inbox --wait --actionable --exclude-led                 # the coordinator's wake-up: skips streams with a live lead
```
Lifecycle:
- `stream open` creates a Herdr tab `lead-<name>` with cwd `$COORD_HOME/streams/<name>/` and env `COORD_STREAM`, `COORD_HOME`, `COORD_ROLE=lead` (plus `CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1` while the advisor is disabled). It starts `claude --name lead-<name> --plugin-dir plugins/coord-lead --plugin-dir plugins/coord-ui --settings '{"crossSessionInbound":"accept"}' --permission-mode auto --model M --effort E`, with `--resume <session>` when `stream.json` records a lead session that has a transcript (and no `--fresh`), else `--session-id <id>`. It records `lead: {session_id, pane, tab, model, effort, started, status}` in `stream.json`, then sends one kickoff prompt telling the lead to load the `coord-lead:lead-protocol` skill.
- A live lead is left alone (`open` prints where it is). A lead whose kickoff was never sent gets it on the next `open`; a kickoff is never sent twice.
- **Folder trust once per stream directory**: the first `open` of a stream stops at Claude Code's trust dialog for `$COORD_HOME/streams/<name>/`. When `agent start` fails, `open` reads the pane and adds a todo naming the tab and exits 0: "folder-trust dialog" only when the screen shows it, otherwise the actual error (timeout, not ready). Answer the dialog in that tab, then run `coord stream open <name>` again to send the kickoff. If no Claude agent was detected, the tab is left for you to inspect: the next `open` refuses to close and restart it until you run `coord stream close <name>`.
- **Plugins load per session**: `--plugin-dir` is passed again on every resume; `coord stream open` does that for you, so resume a lead with `open`, not with a bare `claude --resume`.
- **Herdr 0.9.1 caveat**: it can misread a question dialog in a *named* Claude session as idle (fixed in 0.9.5). So coord types into a lead's pane only the kickoff (and `/exit` on `stream close`, the same stop as `coord close`); all other traffic goes through `SendMessage`.
- `stream close` keeps `lead.session_id`; the next `open` resumes it. `stream list` shows `lead=live:lead-<name>|closed:lead-<name>|none`, `stream show` a `## Lead` section.

The `coord-lead` plugin (`plugins/coord-lead`): the `lead-protocol` skill (the lead's role: read `$COORD_HOME/lead-rules.md`, stopping if it is missing, then the ledger and its own tasks; tag every task and todo with `--stream`; keep one `coord inbox --wait --actionable --stream $COORD_STREAM` armed; review its own workers in a sub-agent; record milestones with `coord stream note`; answer the coordinator with `SendMessage`; escalate cross-stream issues) and a `Stop` hook that appends `{ts, session_id, text}` (the turn's `last_assistant_message`, capped at 200 KB with `truncated: true`) to `$COORD_HOME/streams/<name>/answers.jsonl` under a lock. The hook does nothing without a valid `COORD_STREAM` naming an existing stream and always exits 0. `$COORD_HOME/lead-rules.md` is yours to write: personal standing rules every lead reads at start.

Wake-ups per consumer: the coordinator keeps `$COORD_HOME/inbox.cursor`; each stream keeps `streams/<name>/inbox.cursor` (started at the newest entry when the lead is first opened), so neither consumes the other's events. `--exclude-led` checks live leads in Herdr at most every 10 s; if Herdr cannot be asked, it counts no lead as live (the coordinator wakes). Events of a stream whose lead died while they were unread may already be past the coordinator's cursor; `coord inbox --stream <name>` still shows them. The worker cap is global: leads launch through `coord launch`, which counts every stream's workers.

## Board

`coord board [--stream S] [--all] [--once]` shows workers, leads and hand-offs as columns: Needs you, Working, Review, Done (24h; `--all` for older and to lift the 8-card cap per column), Idle (exited and idle_no_report are marked, not success). Keys: `q`, `s` stream filter, `a` all/24h, `r` redraw. Read-only. `coord board --pane` opens it in a Herdr tab labelled `board` (not focused; reused if present).

## Model and effort
Tiers in `policy.json`: routine = Sonnet 5.5 / medium, complex = Opus 5.5 / high, exceptional = Fable 5.2 / high (needs Claude Code 2.1.321). Escalation ladder: Opus 5.5 / high → Opus 5.5 / xhigh → Fable 5.2 / high.
```bash
coord task add ... --tier complex | --model claude-opus-5-5 --effort high
coord task set <task> --effort xhigh --reason "..."        # before launch (or applies at next relaunch)
coord relaunch <task> --model claude-opus-5-5 --effort high --stop --reason "..."  # same session, new model
```
A relaunch onto another model keeps the session but drops a Fable session's earlier reasoning; to change models, prefer `coord escalate`.
`--model` takes a full id, an id without the `claude-` prefix (`opus-5-5`) or an alias (`opus`, `sonnet`, `fable`, `haiku`); the full id is what is stored and verified.
Every worker gets `--model`, `--effort`, `CLAUDE_CODE_EFFORT_LEVEL` (highest precedence), and `CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1`.
Workers also get `--disallowedTools` denying coordinator-only `coord` subcommands, `herdr`, and edits to `registry.json`, so worker management stays with the coordinator. This is enforced by Claude permissions; it is not an OS sandbox.

## Guardrails and the Workers pane (coord-ui mod)
`plugins/coord-ui` is a Claude Code mod (function hooks) loaded with `--plugin-dir` into the coordinator (`coord-coordinator`) and every worker (`coord launch`), from the toolkit checkout. Its Bash and Monitor guard denies, with a reason the model reads:

| Blocked | Reason given |
|---|---|
| `git push` in any form (`git -C <dir> push`, `--force`, ...) | the user pushes (SSH passphrase); hand them the command |
| `gh ...` | gh only works from the user's laptop |
| `az ...`, `terraform apply/destroy/import`, `terraform state rm/mv`, `make apply` | live Azure/Terraform changes are shown to the user |
| `kubectl`/`helm` aimed at AKS: a `--context`/`--kube-context` naming `aks`, text containing `aks-bap`, or no context given and the kubeconfig's `current-context` naming `aks` | shown to the user. Allowed: `kind-*` contexts, an explicit lab `--kubeconfig`/`KUBECONFIG=`, offline `kubectl kustomize`/`config`, `helm template`/`lint`/... |
| `git commit` whose message (`-m`, `-F <file>`, heredoc, `--trailer`) has `Co-Authored-By:`, `Claude-Session:`, `Generated with [Claude Code]` or `claude.com/claude-code` | no AI attribution in commits |
| `git reset --hard`, `git clean -f...`, `git checkout [--] .`, `git restore .` (not `--staged`) | needs your confirmation; you run it with `!` |

It parses the command with a small shell tokenizer: `&&`, `;`, `|`, subshells, `$(...)`, `env`/`sudo`/`timeout`/`xargs` prefixes, `bash -c`/`eval`, and quoted text (a commit message mentioning `git push` passes). Limits: no alias, function or `$VAR` expansion, no remote commands (`ssh host git push`), and git aliases are not resolved. Edit the rules (commands, subcommands, reasons, markers, offline subcommands) in `plugins/coord-ui/hooks/rules.ts`; a running session reloads the mod when the file changes.

Coordinator only (`HERDR_ENV=1` and `COORD_ROLE=coordinator`, which `coord-coordinator` sets; with `COORD_ROLE` unset, a session whose id is the coordinator `coord coordinator` recorded in `$COORD_HOME/registry.json` counts too): `/workers` opens a **Workers** pane that runs `coord status --json --no-sync` every 5 s while open (task, live ✓/✗, state, report, repos, model/effort with ✓, next action; rows that need you are marked `▲ DIALOG|BLOCKED|REVIEW|IDLE-NO-REPORT|EXITED|MISMATCH|UNVERIFIED`) plus each task's report headline, the watcher state, and a **Needs you** section with the open todos from `coord todo list --json` (number, task, text, where, command). The status line shows `coord: <n> running · <m> need you` every 10 s, plus `· <k> todo` when todos are open. If `coord status` fails, the pane shows the error and the status line clears; if only `coord todo list` fails, the rows stay and the pane shows that error.

Checks: `claude plugin validate plugins/coord-ui` and `claude plugin test plugins/coord-ui`.

## Session hooks (coord-hooks plugin)
`plugins/coord-hooks` is a plain Claude Code plugin with two command hooks that call `coord hook`. It is loaded with `--plugin-dir` into the coordinator and every worker. It exists because rules that live only in a prompt are lost after a compaction or a resume.

| Hook | Coordinator | Worker |
|---|---|---|
| `SessionStart` (startup, resume, compact) → `coord hook session-start` | Prints the role, the path of `prompts/coordinator.md` (with "read it now" if the session did not start in the toolkit folder), the watcher state (starting it if stopped), whether the wake-up is armed, each open task with its next action, and the unread and todo counts. Re-registers the session id. | After a compaction only: points at the brief, the progress file and the result file. |
| `Stop` → `coord hook stop` | Continues the turn once if a task is `running` or `blocked` and no `coord inbox --wait` is armed. | Continues the turn once if the coordinator gave an instruction (kickoff, `coord prompt`, relaunch) and no `blocked`, `ready_for_review` or `failed` report has followed. |

A `Stop` check never fires twice in a row (`stop_hook_active`), and a hook that fails prints a note and exits 0, so it cannot break a session. The role comes from `COORD_ROLE` (set by `coord-coordinator` and `coord launch`); without it, the session `coord coordinator` recorded counts as the coordinator. To cover a coordinator resumed without the launcher, add the same two commands (`coord hook session-start`, `coord hook stop`) to the hooks in your `~/.claude/settings.json`: every other session gets no output from them.

Check: `claude plugin validate plugins/coord-hooks`.

## Escalate a hard question
```bash
coord escalate <task> --question "..." --context "what was tried / completed"   # read-only, next rung up
coord escalate <task> --tier exceptional --question "..."                       # straight to Fable 5.2 / high
coord launch <escalation-task>
```
With no `--tier/--model/--effort`, the escalation takes the next rung above what the task has run on (its own model/effort and earlier escalations): complex tier (Opus 5.5 / high), then Opus 5.5 / xhigh, then exceptional (Fable 5.2 / high). Then feed the answer back with `coord prompt <task> "..."` instead of restarting the work. On some plans, the first Fable use needs your one-time usage-credit consent (`/model fable` in any session); until then a Fable worker stops at startup and `coord launch` reports it.

## Redirect, cancel, close, resume
```bash
coord prompt <task> "new instruction"   # refused by Herdr if the worker is at a dialog
coord cancel <task> [--reason ...]      # stops the worker, closes its pane, keeps worktree + branch
coord close <task>                      # after review: stop a finished worker to free a slot
coord relaunch <task> [--fresh] [--message "..."]   # resume the same Claude session in a new pane; reopens a validated task
coord archive [--days N] [--dry-run]    # move settled tasks to registry-archive.json; --restore <task>|all undoes it
coord kick <task>                       # send the kickoff prompt if launch stopped at a startup dialog
coord cleanup <task> --yes              # remove finished worktrees (refuses if dirty; branches kept)
```

`coord close` on a `ready_for_review` task reminds you that it still needs a verdict. `coord prompt` to a closed worker says to use `coord relaunch --message`; a prompt to a validated task whose worker was kept open sets it back to `running`.

`coord archive` moves tasks out of `registry.json` once they have been `validated` or `cancelled` for 14 days (`--days`), their worker is closed, they have no open todo and no unfinished task depends on them. Task folders, worktrees and branches stay; `coord show <task>` on an archived task says how to restore it. `coord resume` mentions it when 25 or more tasks qualify.

## Watcher and resume
```bash
coord watch start|stop|status|log   # daemon; pid in $COORD_HOME/watcher.pid; log in the coord-workers tab
coord resume                        # reconcile registry vs panes, Git, result files; starts the watcher if stopped
                                    # also rewrites registry paths to repo notes moved to $COORD_HOME/repo-notes
```
The watcher subscribes to Herdr events and re-reads state every 10 s as a fallback. It writes `events.jsonl` and `inbox.jsonl` and shows Herdr toasts. It never types into a pane. Restarting it does not repeat notifications, and completions it missed while stopped are reported once.

## Folder trust
Claude Code asks once per **repository** (worktrees inherit the main repo's trust). A worker of a not-yet-trusted repo stops at the dialog: `coord launch` reports it, the watcher notifies, and **you** accept it in the worker pane, then run `coord kick <task>`. coord never answers that dialog.

Workers also get their task folder with `--add-dir`, and Claude Code asks about that folder too ("Adding a new directory") unless it or a folder above it is trusted. Trust `$COORD_HOME/tasks` once: run `claude` in that folder and accept the dialog. Until then every launch stops there; `coord launch` names the dialog and `coord doctor` warns about it (it reads the trust records in `~/.claude.json`, and says nothing when it cannot read them).

## Files
`$COORD_HOME/registry.json` (coordinator-owned), `registry-archive.json` (tasks moved out by `coord archive`), `policy.json`, `tasks/<id>/{brief.md,progress.md,result.md,status.json,tmp/}` (plus `.report-due` while a report is owed), `events.jsonl`, `inbox.jsonl` (+ `inbox.cursor`), `todo.jsonl`, `watcher.log`, `streams/<name>/{stream.json,ledger.md,answers.jsonl,inbox.cursor}`, `lead-rules.md` (yours). Worktrees: `<worktree_root>/<repo>/<task>` on branch `coord/<task>`; `worktree_root` is `COORD_WORKTREE_ROOT`, else `policy.json`, else `$COORD_HOME/worktrees`. Worktrees isolate files only; they are not a security sandbox.

## Demo
`scripts/demo-setup.sh` creates disposable repos in `$COORD_DEMO_DIR` (default `~/coord-demo`) and `COORD_HOME=~/.local/share/coord-demo`. Remove the demo when done (after `coord watch stop` with that COORD_HOME): close the `coord-demo` Herdr tab, then delete the demo dir and `~/.local/share/coord-demo`.
