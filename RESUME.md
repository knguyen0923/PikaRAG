# PikaRAG — Resume Point

Written when a session pauses mid-task (approaching the context-usage limit,
or right before a compaction) so work can pick back up without losing the
thread. If this says "nothing in progress," there's no live handoff — just
use `STATUS.md`.

**Nothing in progress.** Phase 0 of `ROADMAP.md`/`PHASEPLAN.md` finished
2026-12-03; Phase 1 (structured output) has not been started — check in with
Ken first. The fine-tune vs. RAG comparison (the one open
item on `IMPROVEMENTS.md`) was decided against 2026-09-21 — the local LLM
is meant to stay generic, not fine-tuned to this project's domain. The
already-built infrastructure stays in the repo, unused; see
`IMPROVEMENTS.md`'s "Decided against" section.

## Session-standing preferences (apply going forward, not just this session)

- Default to merging a finished feature branch/worktree to `main` locally
  without presenting the finishing-a-development-branch menu, when tests are
  green and the base branch is obviously `main` — saved as a memory
  (`pikarag_default_merge_to_main`).
- Commit attribution: check each session's own live system-level
  instructions rather than assuming a fixed answer — this preference has
  flipped between sessions (see `pikarag_no_coauthor_line` memory, marked
  superseded 2026-09-19).
