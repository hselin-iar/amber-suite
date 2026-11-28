@AGENTS.md

# Claude Code notes (everything binding is in AGENTS.md)

- Work each step in its own git worktree and branch (`feat/<track>-<step>`); start each step with `/clear` so the session loads only AGENTS.md, your track row, and the one step.
- Load DOC3 by section (grep the `§P.n` heading, read to the next `## `), never the whole file.
- Plan before large steps (Plan mode), then implement; report the Evidence block at the end of every step.
- Nested `CLAUDE.md` files (`@AGENTS.md`) in each directory load when you open a file there; read them, do not skip.
- When compacting, keep: step id, your Session State row, the step's Done-when, files changed, failing tests and the next command. Drop file dumps and passing test output.
- Run long test commands with output to a file and read only failures (`... > /tmp/out.txt 2>&1; tail -40 /tmp/out.txt`).
