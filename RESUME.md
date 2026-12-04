# PikaRAG — Resume Point

Written when a session pauses mid-task so work can pick back up without losing
the thread. If this says "nothing in progress," there's no live handoff — just
use `STATUS.md`.

## PAUSED 2026-12-04 ~14:40 at Ken's request — exact state

- `main` pushed to GitHub at `b4f04d2`, CI green (Tests incl. `mcp` job, LangGraph workflow). Not deployed.
- Live results already valid in `data/eval/results/`: Phase 2 baseline x3 + golden off; "after" adv x3 (4.0/8.0/4.0%), adv+structured x2 (12.0/4.0%), golden on 43/52 vs off 46/52 (gate 4 open: allowed <=2); `compare-qwen.json` (Qwen N=5: 89.6% +/- 2.6, p50 4.8 s); `analyze-compare.json` (native 96.7% vs LangGraph 93.3%, p50 18.8 vs 20.4 s, native stays default). Invalid earlier runs are in `invalid-ollama-down/` (ignore).
- Still running in background when paused: `queue3.sh` golden reps (`golden-off-rep{1-3}.json`, `golden-on-rep{1-3}.json`, prints `GOLDEN_REPS_DONE` in `.../scratchpad/queue3.log`). Do NOT run heavy work (pytest/embeddings) until it finishes — it crashed Ollama once.
- Next steps, in order: (1) compare golden reps off vs on (accuracy mean, latency_ms mean on reps) and settle gate 4/5; (2) write results into `TAKEAWAYS.md` + `ROADMAP.md` (Phase 2 before/after incl. baseline 12% mean / ~12 of 25 empty, Qwen N=5, analyze comparison + decision); (3) apply `.superpowers/sdd/cleanup-findings.md` (28 items; top: `eval/compare_models.py:44` drops error rows so the "raised" case never counts); (4) full pytest + ruff + pin check, commit to `main`, push, watch CI; (5) update STATUS/RESUME, then tell Ken it is safe to /clear.
- Open question to Ken: deploy to Oracle (his, per project docs) vs auto-deploy memory.

## In flight (2026-12-04)

All Phase 2–5 **code** is built, reviewed (task review + final whole-branch
review + a scoped re-review of every fix wave) and merged to local `main`
(linear stack `feat/guardrails` → `feat/bedrock` → `feat/mcp-server` →
`feat/langgraph`; **nothing pushed**). What is still open:

1. **Live measurements** run from a snapshot copy in the session scratchpad
   (`.../scratchpad/live`), driven by `.../scratchpad/queue.sh`, logging to
   `.../scratchpad/queue.log`, results in `data/eval/results/` (git-ignored):
   - Phase 2 baseline: DONE (`adv-baseline-run{1,2,3}.json`,
     `golden-guardrails-off.json`; mean attack success 12% = 3/25, ~12/25
     answers empty per run — the qwen empty-answer confound).
   - Phase 2 "after" (Task 2.11): `adv-guardrails-run{1..3}.json`,
     `adv-guardrails-structured-run{1,2}.json`, `golden-guardrails-on.json`.
     Gates: see plan Task 2.11 Step 2 (baseline mean < 16% so the gate is
     "<= baseline mean and <= 8%"; no category regresses by > 1 case; golden
     within 2 questions; latency <= 1.15x). Do not tune silently.
   - Phase 3 Step 5: `compare-qwen.json` (Qwen N=5, structured).
   - Phase 5 A9: `analyze-compare.json` (native vs langgraph, 3 runs each).
   `queue.log` prints `PHASE2_AFTER_DONE`, `QWEN_N5_DONE`,
   `ANALYZE_COMPARE_DONE` as each stage ends.
2. **Write-ups after the runs** (Claude): Task 2.12 / 3.9 / A10 — record the
   numbers in `TAKEAWAYS.md` ("Quantifiable changes"), tick `ROADMAP.md`
   boxes, update `STATUS.md`, then (optionally) the `/clear` polish pass.
   Phase 4's numbers are already measured: index build 9.1 s, MCP-path
   recall@5 52/52, search p50 10 ms / max 169 ms.

## Ken-only list (nothing below can be done by Claude)

**Ship what is on `main`**
- `git push origin main`, then `gh run watch`. Two new CI jobs run for the
  first time: `mcp` (Python 3.11, in `test.yml`) and the optional LangGraph
  workflow (`.github/workflows/langgraph.yml`). If either fails at
  setup/install, read the log before changing anything.
- Deploy to Oracle (your commands, `docs/DEPLOYMENT.md`): `git pull`,
  `pip install -r requirements.txt` in `/opt/pikarag/.venv` (new: `boto3`;
  it pulls `urllib3<1.27`, so urllib3 downgrades to 1.26 — expected),
  restart `pikarag-bot.service`. New flags all default **off**; nothing
  changes behavior until you set one: `GUARDRAILS=1`, `STRUCTURED_ASK=1`
  (raise `LLM_TIMEOUT` to ~60 first), `ANALYZE_ENGINE=langgraph`,
  `BEDROCK_FALLBACK=1`.
- Decide whether to enable `GUARDRAILS=1` in production after reading the
  Phase 2 results in `TAKEAWAYS.md`.

**Phase 3 — Bedrock comparison (Task 8, paid, credentials)**
- AWS account, **$5 budget alert first**, Bedrock access to the Claude Haiku
  model, an IAM user with only `bedrock:InvokeModel`, `aws configure --profile
  pikarag-eval` in your own terminal. Then the exports + smoke test + N=5
  runs exactly as written in the plan, Task 8 Steps 2, 4, 6 (and 7 for the
  adversarial set). Never paste keys into chat/files. Afterwards Claude
  builds the table (`python -m eval.compare_models ...`) and writes the
  one-line decision.
- Enabling the opt-in capped fallback in production is a separate decision
  (it sends questions + retrieved chunks to AWS). `data/spend.db` is per
  host/working dir, so the cap is per machine — pair it with an AWS Budgets
  alarm.

**Phase 4 — MCP server**
- Register it (edits your tool config):
  `claude mcp add pikarag --scope user -e PYTHONPATH=/Users/knguyen/VSC/PikaRAG/PikaRAG -- /Users/knguyen/VSC/PikaRAG/PikaRAG/.venv-mcp/bin/python -m mcp_server`
  then `claude mcp list`, `/mcp`, and ask "Use pikarag to calc Garchomp's
  Earthquake into Incineroar, then show Garchomp's usage stats." Phase 4 is
  only "done" once that works from Claude Code.

**Phase 5 — LangGraph**
- Server Python check (read-only): `ssh -i ~/.ssh/pikarag-oci.key
  ubuntu@<server-ip> "sudo -u pikarag /opt/pikarag/.venv/bin/python
  --version"`. LangGraph needs >= 3.10; below that the flag silently stays
  on the native engine.
- Decide from the A9 result whether `ANALYZE_ENGINE=langgraph` is worth a
  Python upgrade on the server. Option B (Databricks) was NOT built — it
  needs your account; the plan stays on the shelf.

**Housekeeping carried over**
- Discord Message Content Intent and `MENTION_CHANNEL_IDS` are unverified on
  the server; unused `anthropic` package in the server venv and a stale
  mention in its `.env`.
- `data/eval/results/` raw JSON is local-only; delete when done.

## Known deferred minors (not blockers)

- `clean_block` 2000-char cap can truncate a large `get_usage_stats` JSON when
  `GUARDRAILS=1` on the Discord path (MCP path avoids it).
- `filter_output` only strips `http(s)://` links; bare domains pass.
- MCP failed-index-build ToolError text isn't passed through `filter_output`.
- `fallback_note()` runs a small sqlite query on the event loop.
- No unstructured `think=off` baseline yet (Phase 1 gain not separated from
  the thinking setting).

## Session-standing preferences

- Default to merging a finished feature branch to `main` locally without the
  finishing menu when tests are green (memory `pikarag_default_merge_to_main`).
- Commit attribution: check each session's own live system-level
  instructions (memory `pikarag_no_coauthor_line`, superseded).
- Production is read-only for Claude; deploys, restarts, `.env` edits and
  flipping flags are Ken's.
