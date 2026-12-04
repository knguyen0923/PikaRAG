# PikaRAG — Status

Point Claude at this file after `/clear` to pick up where things left off.
This is a snapshot, not a source of truth — always re-verify against the repo
(`git log`, `git status`, `pytest -q`) rather than trusting this blindly if
it's been a while. Detailed build history (bug postmortems, review findings,
per-feature commit ranges) lives in `git log` and the design docs under
`docs/superpowers/`, not here — this file tracks current state only.

If `RESUME.md` says anything other than "nothing in progress," read it
first — it holds exact in-flight state from a session that paused mid-task,
which is more specific than this snapshot.

## Current state

**`GUARDRAILS=1` is enabled in production since 2026-12-04** (rollback: delete the line from `/opt/pikarag/.env` and restart).

Deployed and live: Discord bot on Oracle Cloud (Always Free tier, systemd,
always-on, $0/month), `/ask` served by self-hosted Ollama (`qwen3.5:9b`,
a thinking model) on a MacBook reached over Tailscale, $0 per query — no
metered API anywhere in the system. 930 tests passing, CI green
(lint + coverage + pinned-dep checks, plus MCP and LangGraph jobs). Data current for Regulation M-C
(345 legal Pokémon, 197 items).

Bot presence now set explicitly on connect (2026-09-22, commit `5c43eb0`):
`on_ready` calls `client.change_presence(status=online, activity=Game("/ask"))`
in `bot/main.py`, so the bot shows online with a "Playing /ask" status while
the process is running and flips to offline automatically when it exits —
purely cosmetic, no change to connect/disconnect behavior (still
`client.run(token)`, blocking until the process is killed).

Added mention-triggered Q&A (2026-09-21, commit `88fcbef`): a new
`MENTION_CHANNEL_IDS` env var lets people @mention the bot for a one-off
answer (`bot/conversation.py`'s `should_respond_to_mention`/
`strip_bot_mention`) in channels separate from the always-on
`CONVERSATION_CHANNEL_IDS` chat channels — no rolling history kept for
mention answers. Deployed to the live Oracle instance (verified 2026-12-03).

A code-review polish pass (2026-09-20/21, commit `db24ca3`) fixed 6 bugs
in the conversational chat feature: the privileged `message_content`
intent was requested unconditionally instead of only when
`CONVERSATION_CHANNEL_IDS` is set (would have crashed the whole bot's
gateway connection on any deployment upgrading without a matching portal
change), unguarded `int()` parsing of that env var, `on_message` replies
with no 2000-char truncation or empty-content guard, `GATE_MESSAGE`
missing from the history-exclusion check, `should_respond` not filtering
content-less messages, and a blocking `answer_with_tools` call left
un-threaded on the event loop. Pulled and restarted on the live Oracle
instance same-day; gateway reconnect confirmed clean in
`journalctl -u pikarag-bot.service`.

Earlier-noted `/ask` error `Could not resolve authentication method...
api_key/auth_token/credentials` — **diagnosed 2026-12-03, not a ChromaDB
error**: that wording is the Anthropic SDK's, and the repo has no Anthropic
import or dependency (the path was removed in the 2026-09-14 local-LLM
migration). It does not occur anywhere in the server's retained journal
(back to 2026-10-31, 483 lines), so it is not recurring; the original
occurrence predates the retained logs and could not be dated. Guarded by
`tests/test_no_stale_llm_clients.py`. Server leftovers to clean up by hand
(Ken): `anthropic` 0.125.0 is still installed in `/opt/pikarag/.venv`, and
`/opt/pikarag/.env` still mentions anthropic (probably a dead
`ANTHROPIC_API_KEY`) — neither is used by current code.

Deploy state verified 2026-12-03 (read-only): the Oracle server is at
`2b36116`, which already contains `88fcbef` (mention Q&A) and `5c43eb0`
(presence), so both are **deployed**. Commits since are docs only. Not
verified (needs `.env` / Discord portal access): Message Content Intent and
whether `MENTION_CHANNEL_IDS` is set on the server.

## Shipped features

One line each — see the plan/spec doc for implementation detail, or
`git log --oneline --grep=<topic>` for the commit history.

- **Core RAG `/ask`** — Chroma vector store + `rag/bm25.py` hybrid
  (Reciprocal Rank Fusion) retrieval, entity-aware filtering
  (`rag/entity.py`) for known Pokémon/item names, a confidence gate that
  refuses to answer out-of-domain questions, source citations.
- **`/analyze`** — agentic variant of `/ask`: the model can call 3 tools
  (damage calc, stored-team lookup, usage stats) via Ollama's native
  tool-calling before answering. `docs/superpowers/plans/2026-09-19-agentic-tool-calling.md`.
- **Conversational chat** — plain messages (no slash command) in
  admin-designated channels (`CONVERSATION_CHANNEL_IDS` env var, off by
  default) reuse `/analyze`'s tool-calling loop, extended with a short
  rolling per-channel history for natural follow-ups. Requires Discord's
  Message Content Intent, enabled for this bot.
  `docs/superpowers/plans/2026-09-21-conversational-chat.md`.
- **Mention-triggered Q&A** — `@bot "question"` in channels listed in
  `MENTION_CHANNEL_IDS` gets a one-off answer via the same tool-calling
  loop, with no persisted history (each mention stands alone). Separate
  opt-in from `CONVERSATION_CHANNEL_IDS`; same Message Content Intent
  requirement.
- **Structured `/ask`** — behind `STRUCTURED_ASK=1` (default off):
  Ollama `format`-constrained JSON (`rag/schema.py`, `rag/structured.py`),
  every cited chunk ID checked against the chunks retrieval returned, one
  retry with the error fed back, then a safe fallback; short source tags in
  the reply; status/retries logged (with a guarded SQLite column migration);
  `scripts/run_eval.py --structured` reports the validity rates.
  `docs/superpowers/plans/2026-12-03-phase-0-1-structured-output.md`.
- **Local LLM, self-hosted** — `OllamaAnswerer` (`rag/answer.py`) replaced
  paid Claude Haiku entirely; a `CircuitBreaker` short-circuits `/ask`
  when the host is unreachable instead of paying a full timeout per call.
  Currently served from a MacBook (not the originally-planned Windows
  laptop), with a LaunchAgent making the required `OLLAMA_HOST=0.0.0.0`
  setting survive reboot/logout, and `scripts/llm_toggle.sh {on|off|status}`
  for turning that host on/off on demand — see `docs/DEPLOYMENT.md`
  section 3.
- **Damage calculator** (`damage_calc/`) — ported `@smogon/calc` logic:
  spread moves, weather/terrain (including auto-derivation from setter
  abilities), screens, Tera types, 6 type-immunity abilities, Intimidate.
- **Team memory** — Pokepaste import (`/import`), incremental team
  building (`/scout`), SQLite-persisted, surfaced via button-driven
  Discord UI (`/team`) and fed into `/calc`/`/ask` as context.
- **Data pipeline** (`pipeline/`) — PokéAPI + Pikalytics fetch/merge,
  schema validation and per-job freshness checks before any live data
  swap, regulation-aware (re-derives everything on a legal-list rotation
  without a code change).
- **Prompt-injection guardrails** (`GUARDRAILS=1`, default off) -
  `rag/guardrails.py` + `bot/tool_guard.py`: context isolation, input
  sanitizing, tool-argument validation, output filtering; 25-case adversarial
  eval (`scripts/run_eval.py --adversarial`). Attack success 12% -> ~5%.
- **Bedrock** - `rag/bedrock.py` Claude Haiku answerer with a hard monthly
  spend cap (`rag/spend_cap.py`) and an opt-in `/ask` fallback
  (`BEDROCK_FALLBACK`, default off); `eval/compare_models.py` for the
  model comparison.
- **MCP server** (`mcp_server/`, local, read-only) - retrieval, usage stats
  and damage calc as MCP tools; separate Python 3.11 venv and CI job.
- **LangGraph `/analyze` engine** (`ANALYZE_ENGINE=langgraph`, default
  native) - same tool loop as a graph, with a 10-case engine comparison.
- **Eval harness** (`eval/`, `scripts/run_eval.py`) — 52-entry golden
  Q&A set, `recall@5` gated in CI against the real embedder/index,
  `--with-answers` for on-demand live-model answer-quality checks.
- **Observability** — every `/ask` call logged to SQLite
  (`rag/observability.py`), with retention pruning and owner-only
  `/debug-last` / `/stats-summary` / `/llmstatus` commands.
- **CI** — `ruff` lint, `pytest --cov`, and a check that every pinned
  dependency in `requirements.txt` carries an explanatory comment.

## What's left

`ROADMAP.md` holds the phase plan. **Phases 0-5 are all built, reviewed and
on `main`** (CI green) and **deployed to Oracle** (flags off).
Phase 5 took Option A (LangGraph); Option B (Databricks) was deliberately not
built. Measured results for every phase are in `TAKEAWAYS.md`.

**Open, all Ken's** (exact commands in `KEN_TODO.md`):
- ~~Deploy `main` to Oracle~~ done 2026-12-04 (server at `8282d5b`, `/ping` verified; all new flags off).
- ~~Register the MCP server~~ done 2026-12-04; all three tools verified from Claude Code (Phase 4 complete).
- Optional Bedrock/Haiku runs for Phase 3 (~$0.03; needs AWS setup).
- ~~Server housekeeping~~ done 2026-12-04: `anthropic` package and stale `.env` comment removed; `MENTION_CHANNEL_IDS` set; Message Content Intent working (bot connects with it requested).
- Flag decisions: `GUARDRAILS` (gate 4 met over 6 reps: -1.5 golden
  questions vs <= 2 allowed), `STRUCTURED_ASK` (raise `LLM_TIMEOUT` to ~60
  first), `ANALYZE_ENGINE=langgraph` (not worth it), `BEDROCK_FALLBACK`.

**Phase 2 gate 4 (final):** over 6 golden reps, guardrails off scores 47.0/52
and on 45.5/52, a 1.5-question drop (gate <= 2: met; the first 3 reps alone
showed 2.3). An unstructured `think=off` baseline scored ~67%, so structured
output (not just the thinking setting) accounts for the accuracy gain. Details
in `TAKEAWAYS.md`.

**Known limitation, not fixable from this repo:** Pikalytics hasn't
published a ranked-ladder format code for Regulation M-C yet, so Farfetch'd
and Sirfetch'd have no usage data. Re-check later, update
`PIKALYTICS_FORMAT_CODE` (`pipeline/fetch_pikalytics.py`), re-run
`refresh_pikalytics_job`.

**Decided against (2026-09-21):** fine-tune vs. RAG comparison. The local LLM
stays generic; the infrastructure remains in the repo unused
(`scripts/generate_finetune_data.py`, `notebooks/finetune_qwen3.5.ipynb`,
`docs/finetuned-model-serving.md`).

## Useful pointers

- `KEN_TODO.md` - Ken's remaining steps, with commands
- `ROADMAP.md` - phase plan (Phases 0-5) with ticked tasks
- `TAKEAWAYS.md` - portfolio retrospective and the measured numbers
- `docs/history/original-project-plan.md` - original pre-build plan (historical)
- `docs/DEPLOYMENT.md` - step-by-step deploy runbook, incl. flag rollbacks
- `docs/finetuned-model-serving.md` - unused fine-tune serving notes
- `docs/superpowers/plans/` and `docs/superpowers/specs/` - design docs and
  implementation plans behind each feature (Phase 0-1 plan is
  `2026-12-03-phase-0-1-structured-output.md`)

## How to re-orient fast

```bash
git log --oneline -10        # what shipped most recently
git status                   # anything in flight
pytest -q                    # confirm the suite still passes
```

<!-- STATUS_COMMIT: 8b8fcf7 -->
<!-- This HTML comment is machine-read by a Stop hook (.claude/settings.json)
     that nags to refresh this file whenever HEAD moves past this hash.
     Update it to the current `git rev-parse --short HEAD` every time you
     update this file. -->
