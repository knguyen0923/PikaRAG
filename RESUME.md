# PikaRAG — Resume Point

Written when a session pauses mid-task (approaching the context-usage limit,
or right before a compaction) so work can pick back up without losing the
thread. If this says "nothing in progress," there's no live handoff — just
use `STATUS.md`.

## In progress: Phase 1 (structured output + citations) — branch `feat/structured-ask`

Plan: `PHASEPLAN.md` (Phase 1 starts at "PHASE 1"). Phase 0 is finished and on
`main` (2026-12-03). Last updated 2026-12-03.

### Done on the branch (8 commits ahead of `main`, 701 tests pass, ruff + pin check clean)

| Task | What | Commit |
|---|---|---|
| prep | `data/eval/results/` git-ignored | `0eade0d` |
| 1.2 | `rag/schema.py` (`AskAnswer`), pydantic pinned | `f041ff5` |
| 1.3 | `rag/structured.py` validation / retry / fallback | `81a4b0d` |
| 1.4 (code) | `OllamaAnswerer.answer_structured`, `CircuitBreaker.answer_structured` | `9087d89` |
| 1.5 | `build_context_block(with_chunk_ids=...)` | `28b92cb` |
| 1.6 | structured path in `bot/commands/ask.py` | `079a082` |
| 1.7 | observability columns + guarded migration, `/debug-last` line | `f30e02f` |
| 1.8 | `STRUCTURED_ASK` flag, `.env.example`, `docs/DEPLOYMENT.md` | `3ea2ba5` |
| 1.9 | `summarize_structured`, `run_eval.py --structured` | `70ee0a5` |
| 1.1 (script) | `scripts/check_structured_output.py` written, **not yet run** | `86c7dc0` |

### What is missing, in order

0. **UPDATE 2026-12-03 ~21:15:** baseline is DONE — 41/52 passed, 2055s, saved at
   `data/eval/results/baseline-unstructured.json` (7 of 11 failures were empty
   replies). Spike is DONE — `think=off` chosen (see `rag/answer.py`, commit
   `6209bdf`). Structured eval run 1 and run 2 were started in the background
   from a snapshot (`.../scratchpad/structured-snapshot`), writing
   `data/eval/results/structured-run{1,2}.json` / `.log` and `evals.done` when
   both finish. Next: check the four acceptance gates, then Task 1.11.
   Items 1–2 below are therefore finished; kept for history.
1. **Task 1.0 baseline — (finished, see above).** Unstructured
   eval was started from a snapshot copy of the repo (so branch edits can't
   affect it) at
   `/private/tmp/claude-501/-Users-knguyen-VSC-PikaRAG-PikaRAG/093695b3-b3cb-4003-a6a6-292d2399185b/scratchpad/baseline-snapshot`,
   writing `data/eval/results/baseline-unstructured.json` and
   `baseline.log` (final line has `exit=` and `elapsed=`). Needs: passed/48
   and elapsed time recorded. If the process died or the scratchpad was
   cleared, re-run **from `main`'s code** (not this branch):
   `PYTHONPATH=. LLM_TIMEOUT=90 .venv/bin/python scripts/run_eval.py --with-answers --output data/eval/results/baseline-unstructured.json`
   (`PYTHONPATH=.` is required; `LLM_HOST` comes from `.env`; the results
   directory must exist). A non-zero exit just means some questions failed.
2. **Task 1.1/1.4 step 5 — run the spike (3 runs).** After the baseline
   finishes (same Ollama host; don't run concurrently):
   `PYTHONPATH=. LLM_HOST=... .venv/bin/python scripts/check_structured_output.py --think default|off|on`.
   Then set `STRUCTURED_THINK` / `STRUCTURED_NUM_PREDICT` in `rag/answer.py`
   from the result (pick 0 unparseable + best clean rate; ties → `off`; drop
   the `think` key if the Ollama version needs it omitted). If unparseable
   > 20% with every setting, stop and tell Ken.
3. **Task 1.10 — live structured eval, twice**, then compare with the
   baseline against the gates (final_valid ≥ 95%, accuracy within 2 of
   baseline, fallback ≤ 5%, median latency ≤ ~1.5× baseline). Stop and tell
   Ken if any gate fails; don't tune silently.
4. **Task 1.11 — record and finish:** numbers into `TAKEAWAYS.md` and the
   `X%` in `ROADMAP.md`; tick Phase 1 boxes; `STATUS.md` (new feature line,
   flag documented as **off in production**, test count, `STATUS_COMMIT`
   marker); whole-branch `/code-review`; full pytest + ruff + pin check;
   merge to `main` locally (saved preference).
5. **Ken only:** `git push origin main` (main is 7+ commits ahead of
   origin, nothing pushed yet); deploy with the flag off, then separately
   enable `STRUCTURED_ASK=1` on the server; Discord Message Content Intent
   and `MENTION_CHANNEL_IDS` check; remove the unused `anthropic` package
   from `/opt/pikarag/.venv` and the anthropic mention in `/opt/pikarag/.env`.

### Deviations from PHASEPLAN.md worth knowing

- `pydantic==2.13.5` pinned (the version in the venv), not the plan's 2.10.3.
- Test files: new imports (`json`, `sqlite3`, etc.) were put at the **top** of
  `tests/test_bot_ask.py`, `test_rag_observability.py`, `test_eval_metrics.py`
  instead of mid-file, because ruff `E402` would fail otherwise. No existing
  test body was changed.
- `bot/main.py` passes `structured=True` to `ask_response_async` **only when**
  the flag is on. An existing test stubs that function with a fixed signature,
  so passing it unconditionally broke it; this keeps the default call identical.
- `scripts/check_structured_output.py` catches `ValueError` (covers both
  `JSONDecodeError` and pydantic's `ValidationError`) instead of the plan's tuple.
- Nothing has been run against the live model on this branch yet, so the
  structured path is verified only by unit tests with fakes.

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
