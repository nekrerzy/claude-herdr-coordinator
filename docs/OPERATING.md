# Operating guide: Herdr coordinator + Claude workers

Toolkit: wherever you cloned it; `scripts/install.sh` links `coord` and `coord-coordinator` into `~/.local/bin` (see `README.md`).
State: `~/.local/share/coord` (override with `COORD_HOME`; the demo uses `~/.local/share/coord-demo`). With projects, each project has its own home under `~/.local/share/coord/projects/<name>/` (see Projects below).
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

## Projects: one coordinator each
A project is a full coord home with its own coordinator, Claude memory, Herdr workspace, watcher, todos, inbox, streams, tasks and worktrees. Projects live in `<root>/projects/<name>/` (`<root>` is `COORD_ROOT`, default `~/.local/share/coord`). Without `--project` or `COORD_PROJECT`, coord works on `<root>` itself exactly as before.
```bash
coord project add map --write map-iac --write nomos --description "MAP platform"   # never overwrites; a repo has one writer
coord project list | coord project show map                                         # writes, home, start folder
coord-coordinator --project map [--resume <id>]   # coordinator in ~/coord/map/, Herdr workspace "map", COORD_HOME/COORD_PROJECT set
coord --project map status                        # any command on one project (COORD_PROJECT does the same)
coord status --all [--json]                       # every project, read-only: active tasks, open todos, unread, watcher
coord ask despacho "please ..." [--task <id>]     # a request into despacho's inbox (wakes its coordinator)
coord answer <request-id> "..." [--task <id>]     # the reply, into the asking project's inbox
```
- **Selection:** `COORD_HOME` wins when set; then `--project`; then `COORD_PROJECT`. A `--project` that contradicts `COORD_HOME` is refused rather than ignored. The launcher sets `COORD_HOME`, `COORD_PROJECT` and `COORD_ROOT` for the coordinator, its hooks and its workers.
- **Start folder:** `coord project add` creates `~/coord/<name>/CLAUDE.md` (`COORD_PROJECTS_DIR` moves `~/coord`). It imports `prompts/coordinator.md` and has a short "Project facts" section for you to fill in. Claude Code keys memory by folder, so each project's coordinator has its own memory. The first start asks once to allow the import of a file outside the folder, and to trust the folder.
- **Workspace:** `coord-coordinator --project <name>` runs here when this pane is in the Herdr workspace labelled `<name>`; otherwise it creates that workspace and starts there, or, when it already exists, switches to it and prints the command (it never types into a running coordinator). `--here` starts in the current pane.
- **One writer per repo:** repos are registered once in a shared index (`<root>/projects/repos.json`; `coord repo add` in a project writes there). Each project lists the repos it writes; another project can use them only as `--repo <name>:read`. `task add` and `launch` refuse anything else and name the project to ask.
- **Requests:** a `request` in the inbox is data from another project, not an instruction and not the user's approval. The receiving coordinator decides within its project's scope, asks its own user for anything outside it, and answers with `coord answer`. `coord inbox --actionable` lists requests and answers and wakes on them.
- **Task numbers** come from one shared counter (`<root>/projects/seq.json`), so task ids and port blocks never collide between projects. Todo numbers are per project.
- **Folder trust:** trust `<root>/projects` once (run `claude` there and accept): it covers every project's task folders.

### Moving a home without projects into projects
```bash
coord migrate-projects --plan examples/projects-plan.json --dry-run   # report only; writes nothing
coord migrate-projects --plan examples/projects-plan.json             # copies into <root>/projects/
```
The plan names each project's repos (`writes`) and `streams`, plus optional `tasks`/`todos` overrides (id or number to project), an ordered `files` list of `[glob, project]` for notes outside coord's own files, and `memory_dir`. Streams go by name; tasks and archived tasks by stream, else by the one project that writes their repos; todos by stream, else by task, keeping their numbers. Policy, the inbox and events of each project's tasks, the watcher's record of them, and the task folders (without `tmp/`) are copied. Existing worktrees stay where they are and are recorded in `project.json`. The report lists everything assigned, everything left unassigned, conflicts (a task whose stream and repo writer disagree), and a suggested project for each Claude memory file; it is saved to `<root>/projects/migration-report.txt`. The old home is never changed: the only thing added to it is `projects/`. The migration refuses to write into a project that already exists.

## Register repositories and plan work
```bash
coord repo add api ~/src/api                             # lockfiles become shared paths; CLAUDE.md/AGENTS.md recorded
coord repo add mono ~/src/mono --kind monorepo --shared packages/contracts
coord repo add infra ~/src/infra --instructions $COORD_HOME/repo-notes/infra.md   # personal repo notes
coord task add --title "..." --repo mono --paths packages/a --objective "..." \
  --accept "..." --validate "pytest packages/a"          # routine tier by default
coord task add ... --ownership "minimal diff; the user owns this code"   # optional brief line (or "you own this module; restructure as needed")
coord task add --title "..." --repo api --tier complex ...
coord task add --title "..." --repo web --repo api:read --depends-on t003 ...
coord task add --title "survey X" --repo api --readonly  # research; shares the checkout
coord task add --title "survey X" --repo api --readonly --engine agy   # research by Gemini (see below)
coord launch <task> [--dry-run]                           # worktree + pane + worker + kickoff
```
Repo notes (extra per-repo rules such as access limits) are personal: keep them in `$COORD_HOME/repo-notes/`, never in the toolkit repo; `examples/repo-notes.example.md` shows the format.
`launch` refuses: a duplicate live worker, unmet dependencies, more than `max_active_workers` (default 10) live workers (the error names the finished idle ones; a closed worker holds no slot), paths that overlap a task still `running` or `blocked` in the same repo (`--allow-overlap` overrides), or calls from a worker. An overlap with a task that is `ready_for_review` is printed as a note about merge order, not refused: each task has its own worktree and branch.

## Status and inspection
```bash
coord status [--finished|--json]   # task, repos, worker@pane, model/effort (✓ = verified from transcript), state, live, report, next
coord show <task>             # brief/progress/result, commits + diffstat per worktree, events, token usage
coord peek <task>             # the worker's terminal
coord verify [task]           # requested vs actual model/effort/advisor, recorded vs Herdr session id; OK, MISMATCH, UNVERIFIED or FALLBACK (<model>) after a safety-classifier fallback
                              # plus, after `coord review`, the reviewer model requested vs observed (OK, MISMATCH)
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

No text gates: every filter here (wake kinds, required headline, todo creation) works on enumerated, typed fields that `bin/coord` validates, never on words in free text or Markdown headings. The coordinator's review of the actual work is `coord review` (next section); the verdict is a schema-checked JSON record, not text.

## Evidence review (`coord review`)
A model from another lab judges Claude's work: Gemini 4 Neon through the `agy` CLI, with a Claude reviewer when agy cannot give a verdict.
```bash
coord review <task>              # Herdr tab review-<task>; waits, then prints the verdict and the coord set line
coord review <task> --inline     # in this terminal (also used when not inside Herdr); use it when PATH matters:
                                 # the tab gets PATH, COORD_REVIEW_ROOT and COORD_AGY_DIR, but its shell profile may
                                 # change PATH again
     [--run <id>] [--keep-scratch] [--keep-tab]
```
What it does:
1. Clones each of the task's worktrees (`git clone --no-hardlinks`, detached at the branch HEAD, `origin` removed) into a scratch folder outside `$COORD_HOME`: `$COORD_REVIEW_ROOT`, else policy `review.scratch_root`, else `$XDG_CACHE_HOME/coord/review/<project>/<task>/<run>/`. The worker's worktree is never the reviewer's working folder; uncommitted paths there are counted and left out of the review. The clones are deleted after the run (`--keep-scratch` keeps them).
   Then, because the sandboxes have no network and a read-only home, each clone that is a uv project (`pyproject.toml` + `uv.lock`) gets `uv sync --frozen` before the reviewer starts (outside the sandbox, with network, exactly the lockfile; log in `review/<run>/prepare-<repo>.log`), and the reviewer's commands run with `UV_OFFLINE=1` and `UV_CACHE_DIR` inside the scratch folder, so `uv run …` validation commands work as written. A failed sync is written into `REVIEW.md` and the review goes on. Other toolchains are not prepared.
2. Writes `REVIEW.md` (acceptance criteria, validation commands, objective and details from the task, each clone with its branch, head, base and the `git diff <base>..HEAD` to read, the rules, the answer format) plus copies of `result.md` and `brief.md` into that folder.
3. Runs `agy --model <review.agy_model> --sandbox --mode accept-edits --output-format stream-json --json-schema <schema> --settings <agy-settings.json> --print-timeout <n>s -p "<read REVIEW.md…>"` with the scratch folder as its working folder and `TMPDIR` inside it. agy's `-p` takes the prompt as its value, so it comes last. The tab shows each command the reviewer runs.
4. Validates the answer against `schemas/review-verdict.schema.json` (the reviewer fills `verdict`, `summary`, `findings[]` with `file`, `line`, `summary`, `failure_scenario`, and `commands[]` with `cmd`, `exit_code`, `output_tail`; coord adds `reviewer` with the engine and the model actually used, `fallback_reason`, `task`, `run_id`, `created`, `reviewed` commits). An answer that fails the schema is sent back once in the same agy conversation (`--conversation`).
5. Falls back to Claude (`claude -p` with the same prompt and schema, `review.claude_model`/`review.claude_effort`, default Opus 5.5 / high) when agy is not on PATH, exits non-zero, times out (`review.timeout_minutes`, default 40), reports a quota or rate limit (`quota`, `RESOURCE_EXHAUSTED`, `rate limit`, `429`, `prepaid balance` in its error or stderr), or fails the schema after the retry. `fallback_reason` records why, and the printed verdict, `review.md` and the evidence line all say so. If the Claude reviewer fails too, `coord review` exits 1 and stores no verdict; review manually.
6. Stores `review.json` and `review.md` in the task folder (each run's prompt, settings, schema, logs and copies under `tasks/<id>/review/<run>/`), logs a `review` event, and prints the verdict, findings, commands with exit codes, the `coord set <task> validated|failed --evidence "..."` line and, unless PASS, a `coord prompt <task> "..."` line with the findings. It never changes the task state; `coord show --brief` shows the latest verdict.

In a tab, the run is `sh -c '<coord review --inline …>; echo $? > review/<run>/exit-code'`. The waiting `coord review` returns as soon as the run writes `done.json`, and fails (exit 1, tab left open) when the command exits without a result, the tab disappears, or the deadline (2 × `review.timeout_minutes` + 15 min) passes. One review per task at a time: a second one fails at once (`another review of <task> is running`), before opening a tab.

Guardrails (Claude hooks do not run in agy, so they come from the reviewers' own sandboxes and settings):
- agy: always `--sandbox` (commands get no network and a read-only filesystem outside the scratch folder), never `--dangerously-skip-permissions`. The per-session settings (`--settings`, never saved) set `enableTerminalSandbox` and `toolPermission: proceed-in-sandbox` (sandboxed commands run; anything that would leave the sandbox needs an approval that print mode denies) and deny `git push`, `gh`, `az`, `aws`, `gcloud`, `gsutil`, `kubectl`, `helm`, live Terraform/OpenTofu, `pulumi`, `make apply`, publishing, `curl`, `wget`, `ssh`, `scp`, `rsync`, `sudo`, `coord`, `herdr`, `agy`, `claude`, writes to `$COORD_HOME`, the worktrees and the source checkouts, all URL tools and MCP. The list mirrors `plugins/coord-ui/hooks/rules.ts`.
- Claude: `--permission-mode dontAsk`, `--setting-sources ""` (no user or project settings), `--strict-mcp-config`, no Edit/Write/NotebookEdit/WebFetch/WebSearch/Agent, and Bash only inside Claude Code's sandbox with `failIfUnavailable` (it refuses to run unsandboxed) and the same command denials. `TMPDIR` is `/tmp` for this process: the sandbox puts Unix sockets there and a long path makes it fail to start.
- `coord review` is coordinator-only (workers get `Bash(coord review *)` denied and the command refuses `COORD_ROLE=worker`).

`coord verify <task>` adds a line for the latest review: the engine, the requested and the observed model (for agy re-read from its own record, `~/.gemini/antigravity-cli/brain/<conversation>/.system_generated/logs/transcript.jsonl`; `COORD_AGY_DIR` overrides the folder), and OK, MISMATCH or UNVERIFIED. A Claude fallback is shown in brackets; it is not a mismatch.

## Research tasks on Gemini (`--engine agy`)
A read-only research task can run on Gemini 4 Neon through the `agy` CLI instead of a Claude worker, interactive in a Herdr tab you can watch and type into like any worker. Claude stays the builder: `--engine agy` requires `--readonly`, and code changes always go to Claude workers.
```bash
coord task add --title "which coord subcommands have tests" --repo ai-pro --readonly --engine agy [--tier complex]
coord launch <task> [--dry-run]       # then prompt, show, peek, verify, cancel, close, relaunch as for any worker
```
Tiers (`agy_tiers` in `policy.json`): routine = `gemini-4-neon` / medium, complex = `gemini-4-neon` / high, exceptional = `gemini-4-neon` / xhigh. `--model`/`--effort` take an agy base model (`gemini-4-neon`, `gemini-4-carbon`, `gemini-4-hydrogen`) and an effort it offers (Carbon has no xhigh), or agy's combined id (`--model gemini-4-neon-high`). `agy models` lists them.

What `coord launch` does for an agy task:
1. Clones each of the task's repos into `tasks/<id>/repos/<repo>` at the commit checked out in the registered checkout (committed state only; the clone has no remote). The worker never sees or touches the registered checkout. A relaunch keeps the clones; `coord cleanup <task> --yes` removes them.
2. Writes the brief (the same one a Claude worker gets, with the clone paths and a short "Running in agy" section from `prompts/agy-worker.md`) to `tasks/<id>/brief.md` and `tasks/<id>/AGENTS.md`. The task folder is agy's workspace; nothing is written into a repository.
3. Writes per-session settings to `$COORD_HOME/agy-settings/<id>.json`, outside the workspace. They trust the task folder, and only it, for that session (`trustedWorkspaces`): agy otherwise asks "Do you trust the contents of this project?" for every new folder, since its trust is by exact path (`trustedWorkspaces` in `~/.gemini/antigravity-cli/settings.json`, which coord never writes; session settings are not saved there).
4. Opens tab `<id>` and starts `agy --model <base> --effort <effort> --mode plan --sandbox --settings <file>` in it (Herdr agent kind `agy`; `--conversation <id>` on a relaunch), then sends the kickoff with `herdr agent prompt`, as for Claude. The kickoff ends with `(coord launch <marker>)`, by which coord finds agy's conversation id in its records (agy reports it to Herdr only through Herdr's optional `antigravity-cli` hook).

Guardrails: agy's terminal sandbox lets shell commands see only the workspace (the task folder), with no network. The settings are the reviewer's (see above) with three changes: writes in the task folder are allowed without asking (`write_file(<task folder>)`; in testing agy once refused a `result.md` write there without it); `coord report` is allowed to run outside the sandbox (`command(coord report)`, `unsandboxed(coord report)`), because `$COORD_HOME` is not visible inside it; and instead of denying all of `coord`, they deny the coordinator's subcommands (the same list as the Claude workers' `--disallowedTools`). agy refuses a line that chains another command onto `coord report` (`coord report … && touch x` was refused in a print-mode test). Every other request to leave the sandbox is denied. Never `--dangerously-skip-permissions`.

What works as for Claude workers, and how:
- Reports, inbox and wake-ups: the worker runs the same `coord report`; the watcher reads `status.json` as for any worker.
- `idle_no_report`, `exited`, `blocked_dialog`: from Herdr's screen detection of agy (idle footer, spinner, its permission/question/trust dialogs). An agy pane counts as the worker only while Herdr sees agent kind `agy` in it. Herdr notes that agy can be idle while its own background tasks still run; the worker is told not to use them.
- `coord verify`: reads the model of agy's last model response from `~/.gemini/antigravity-cli/brain/<conversation>/.system_generated/logs/transcript.jsonl` (`COORD_AGY_DIR` overrides). agy records base model and effort as one id (`gemini-4-neon-medium`); coord splits it and compares both: OK, MISMATCH, or UNVERIFIED when there is no response yet or the conversation was not found. `coord status`/`show` show the same check, the context and token use (`input_tokens` + `cache_read_tokens` of the last response; usage sums `input_tokens`, `cache_read_tokens`, `output_tokens`).
- `coord prompt`, `peek`, `cancel`, `close` (Esc, `/exit`, then Ctrl+C) work on the agy pane through Herdr.
- `coord relaunch` resumes the conversation with `agy --conversation <id>` (a fresh one when the id was never found or `--fresh`).

Gaps: no session hooks in agy, so nobody reminds an agy worker that a report is due at the end of its turn: the watcher's `idle_no_report` is the signal. No coord-ui guardrails (they are a Claude Code mod); the sandbox and settings replace them. No web access during research (URL tools are denied and the sandbox has no network). `coord review` does not apply (no branch to review): read `result.md` yourself.

## Workstreams
A workstream is a project tracked over time. Its ledger (`$COORD_HOME/streams/<name>/ledger.md`, sections `Next`, `State`, `Decisions`, `Facts`, `Log`) is the durable record; `stream.json` holds name, description, repos and created.
```bash
coord stream add <name> --repo <repo> [--repo ...] [--description "..."]   # name [a-z][a-z0-9-], max 32 chars; repos registered; never overwrites (an identical re-add is an error too)
coord stream note <name> --section next|state|decisions|facts|log --text "..." [--source "..."]
coord stream list | coord stream show <name> [--ledger-only]
coord task add ... --stream <name>; coord todo add --stream <name> [--task <id>]
coord status --stream <name>; coord todo list --stream <name>   # todo list prefixes [stream]
```
`next` and `state` replace their section; `decisions`, `facts` and `log` append `- YYYY-MM-DD <text> (source: <source>)`. `facts` refuse a missing `--source`. Writes take a per-stream lock and are atomic. `stream add` and `stream note` are coordinator-only. A todo with no `--stream` inherits its task's stream (including `--needs-user` items from worker reports).

## Model and effort
Tiers in `policy.json`: routine = Sonnet 5.5 / medium, complex = Opus 5.5 / high, exceptional = Fable 5.2 / high (needs Claude Code 2.1.321). When an attempt falls short, go one rung up with a new focused task: Opus 5.5 / high → Opus 5.5 / xhigh → Fable 5.2 / high.
```bash
coord task add ... --tier complex | --model claude-opus-5-5 --effort high
coord task set <task> --effort xhigh --reason "..."        # before launch (or applies at next relaunch)
coord relaunch <task> --model claude-opus-5-5 --effort high --stop --reason "..."  # same session, new model
```
A relaunch onto another model keeps the session but drops a Fable session's earlier reasoning; to change models, prefer a new focused task. On some plans, the first Fable use needs your one-time usage-credit consent (`/model fable` in any session); until then a Fable worker stops at startup and `coord launch` reports it.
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

A `Stop` check never fires twice in a row (`stop_hook_active`), and a hook that fails prints a note and exits 0, so it cannot break a session. The role comes from `COORD_ROLE` (set by `coord-coordinator` and `coord launch`); without it, the session `coord coordinator` recorded counts as the coordinator. To cover a coordinator resumed without the launcher, add the same two commands to the hooks in your `~/.claude/settings.json`, guarded so they skip sessions where the plugin already runs them: `[ -n "$COORD_ROLE" ] || coord hook session-start` (SessionStart, matcher `startup|resume|compact`) and `[ -n "$COORD_ROLE" ] || coord hook stop` (Stop). Every session that is not the recorded coordinator gets no output from them.

Check: `claude plugin validate plugins/coord-hooks`.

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
```
The watcher subscribes to Herdr events and re-reads state every 10 s as a fallback. It writes `events.jsonl` and `inbox.jsonl` and shows Herdr toasts. It never types into a pane. Restarting it does not repeat notifications, and completions it missed while stopped are reported once.

## Folder trust
Claude Code asks once per **repository** (worktrees inherit the main repo's trust). A worker of a not-yet-trusted repo stops at the dialog: `coord launch` reports it, the watcher notifies, and **you** accept it in the worker pane, then run `coord kick <task>`. coord never answers that dialog.

Workers also get their task folder with `--add-dir`, and Claude Code asks about that folder too ("Adding a new directory") unless it or a folder above it is trusted. Trust `$COORD_HOME/tasks` once: run `claude` in that folder and accept the dialog. Until then every launch stops there; `coord launch` names the dialog and `coord doctor` warns about it (it reads the trust records in `~/.claude.json`, and says nothing when it cannot read them).

## Files
`$COORD_HOME/registry.json` (coordinator-owned), `project.json` (a project home: name, repos it writes, start folder), `registry-archive.json` (tasks moved out by `coord archive`), `policy.json`, `tasks/<id>/{brief.md,progress.md,result.md,status.json,tmp/}` (an agy task adds `AGENTS.md` and `repos/<repo>` clones, and `agy-settings/<id>.json` sits in the home; plus `.report-due` while a report is owed, and after `coord review` `review.json`, `review.md` and `review/<run>/` with that run's prompt, settings, schema and reviewer logs), `events.jsonl`, `inbox.jsonl` (+ `inbox.cursor`), `todo.jsonl`, `watcher.log`, `streams/<name>/{stream.json,ledger.md}`. Worktrees: `<worktree_root>/<repo>/<task>` on branch `coord/<task>`; `worktree_root` is `COORD_WORKTREE_ROOT`, else `policy.json`, else `$COORD_HOME/worktrees`. Worktrees isolate files only; they are not a security sandbox.

## Demo
`scripts/demo-setup.sh` creates disposable repos in `$COORD_DEMO_DIR` (default `~/coord-demo`) and `COORD_HOME=~/.local/share/coord-demo`. Remove the demo when done (after `coord watch stop` with that COORD_HOME): close the `coord-demo` Herdr tab, then delete the demo dir and `~/.local/share/coord-demo`.
