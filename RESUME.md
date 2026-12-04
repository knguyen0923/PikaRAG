# PikaRAG — Resume Point

Written when a session pauses mid-task (approaching the context-usage limit,
or right before a compaction) so work can pick back up without losing the
thread. If this says "nothing in progress," there's no live handoff — just
use `STATUS.md`.

**Nothing in progress.** Phases 0 and 1 are done, on `main`, pushed, CI green.
Phase plans for 2–5 are written (`docs/superpowers/plans/2026-12-03-phase-*.md`)
and committed; no Phase 2–5 code exists. **Start of next session:** read
`STATUS.md` "Not completed yet", then ask Ken which phase to start (the
recommendation is Phase 2 first, because 3 and 4 depend on it). Execute with
superpowers:subagent-driven-development on a new branch; Phase 2's Task 2.4
baseline must be measured before any defense code merges.

Ken-only items (never Claude): deploy/restart/`.env` on Oracle, AWS account
and credentials (Phase 3), Databricks account (Phase 5 option B), `claude mcp
add` registration (Phase 4). Measured Phase 1 results: `TAKEAWAYS.md`; raw eval
JSON is in `data/eval/results/` (git-ignored, local only).

## Session-standing preferences (apply going forward, not just this session)

- Default to merging a finished feature branch/worktree to `main` locally
  without presenting the finishing-a-development-branch menu, when tests are
  green and the base branch is obviously `main` — saved as a memory
  (`pikarag_default_merge_to_main`).
- Commit attribution: check each session's own live system-level
  instructions rather than assuming a fixed answer — this preference has
  flipped between sessions (see `pikarag_no_coauthor_line` memory, marked
  superseded 2026-09-19).
- Production is read-only for Claude; deploys, restarts, `.env` edits and
  flipping flags are Ken's (PHASEPLAN "Global Constraints").
