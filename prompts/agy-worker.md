
## Running in agy (Gemini)

You run in the `agy` CLI, in plan mode, under its terminal sandbox. These rules come on top of the Worker protocol above:
- This is a read-only research task. Do the research now and answer with evidence; do not write an implementation plan or wait for approval of one. Nothing here is a code change.
- Your workspace is the task folder (this file's folder). The repositories listed above are scratch clones under `repos/`: read them, run read-only commands in them, never edit them. Your shell sees only this folder; the original checkouts and the coordinator's files are not visible.
- Write `result.md` and append to `progress.md` in this folder (the paths under "Coordination files").
- `coord report ...` runs outside the sandbox; it is the only command that does. Run it on its own: no `&&`, `;`, pipes or other commands in the same line, or it is refused.
- No network, no pushes, no cloud or cluster CLIs, no other agents: do not use agy's Orchestrator, `/swarm` or subagents.
