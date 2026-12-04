# PikaRAG — Resume Point

Written when a session pauses mid-task (approaching the context-usage limit,
or right before a compaction) so work can pick back up without losing the
thread. If this says "nothing in progress," there's no live handoff — just
use `STATUS.md`.

**Nothing in progress.** Phase 0 and Phase 1 of `PHASEPLAN.md` are finished
(2026-12-03) and merged to `main` locally. Phase 2 has not been started —
check in with Ken first.

Waiting on Ken (none of these are Claude's to do):
- `git push origin main` (nothing has been pushed; `main` is well ahead of origin)
- deploy with `STRUCTURED_ASK` still off, then separately enable it
  (see `docs/DEPLOYMENT.md`; consider raising `LLM_TIMEOUT` first)
- confirm Discord Message Content Intent and `MENTION_CHANNEL_IDS` on the server
- remove the unused `anthropic` package from `/opt/pikarag/.venv` and the
  anthropic mention in `/opt/pikarag/.env`

Measured results are in `TAKEAWAYS.md`; raw per-question outputs are in
`data/eval/results/` (git-ignored, local only). Whole-branch review findings
were triaged: 3 fixed, 1 documented, 4 judged intended/refuted.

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
