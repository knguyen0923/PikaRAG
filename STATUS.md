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

Deployed and live: Discord bot on Oracle Cloud (Always Free tier, systemd,
always-on, $0/month), `/ask` served by self-hosted Ollama (`qwen3.5:9b`,
a thinking model) on a MacBook reached over Tailscale, $0 per query — no
metered API anywhere in the system. 704/704 tests passing locally, **CI currently red on `main`** (see below)
(lint + coverage + pinned-dep checks). Data current for Regulation M-C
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
  `PHASEPLAN.md`.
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
- **Eval harness** (`eval/`, `scripts/run_eval.py`) — 52-entry golden
  Q&A set, `recall@5` gated in CI against the real embedder/index,
  `--with-answers` for on-demand live-model answer-quality checks.
- **Observability** — every `/ask` call logged to SQLite
  (`rag/observability.py`), with retention pruning and owner-only
  `/debug-last` / `/stats-summary` / `/llmstatus` commands.
- **CI** — `ruff` lint, `pytest --cov`, and a check that every pinned
  dependency in `requirements.txt` carries an explanatory comment.

## What's left

`ROADMAP.md` (added 2026-12-03) now holds the forward plan: Phases 0–5
(loose ends, structured output + citation validation, prompt-injection
guardrails, Bedrock comparison, MCP server, optional LangGraph/Databricks).
Phase 0 and Phase 1 are done (2026-12-03). Phase 1's code is on branch
`feat/structured-ask` (merged to `main` locally once reviewed — check
`git branch --merged main`); **nothing is pushed or deployed**, and
`STRUCTURED_ASK` is **off** until Ken enables it. Phase 2 (prompt-injection
guardrails) is next — ask Ken before starting it. Measured results
(2026-12-03, local `qwen3.5:9b`, 52-question golden set, two live runs):
first-attempt valid 98.1% / 96.2%, 98.1% / 100% after one retry, fallback
1.9% / 0%, answers 45/52 both runs vs. a 41/52 unstructured baseline — but
the baseline ran with default thinking (7 of its 11 failures were empty
replies) and structured runs use `think=off`, so the accuracy and speed gain
is mostly that setting. Details in `TAKEAWAYS.md`.

**CI status (2026-12-03):** `main` was pushed at `cf86b7f` (Phase 1 merge);
the CI run failed in 5s *before running any project code* — `ubuntu-latest`
now resolves to Ubuntu 26.04, which has no Python 3.9 build for
`actions/setup-python` (CI must stay on 3.9). Fix is committed locally as
`a423439` (pin `runs-on: ubuntu-24.04`) but **not yet pushed**; waiting on
Ken's go-ahead. Until a run on that fix is green, Phase 1 is untested on CI
(unknown: whether the fresh `torch`/`requirements.txt` install works there).

Nothing on `IMPROVEMENTS.md` — the one remaining backlog item
(fine-tune vs. RAG comparison) was decided against (2026-09-21): the
local LLM is meant to stay generic, not fine-tuned to this project's
domain. The infrastructure stays in the repo unused; see
`IMPROVEMENTS.md`.

Only one known item, and it's external:

- **Known limitation, not fixable from this repo:** Pikalytics hasn't
  published a ranked-ladder format code for Regulation M-C yet, so two
  species new to M-C (Farfetch'd, Sirfetch'd) have no usage data. Re-check
  once their M-C ladder has enough data to publish a format code, update
  `PIKALYTICS_FORMAT_CODE` (`pipeline/fetch_pikalytics.py`), re-run
  `refresh_pikalytics_job`.

## Useful pointers

- `ROADMAP.md` — multi-phase backlog (Phases 0–5) for the Lockheed AI
  Engineer fit; work one phase at a time, check in with Ken before each
- `PHASEPLAN.md` — detailed implementation plan for ROADMAP Phase 0
  (loose ends) and Phase 1 (structured output + citation validation)
- `IMPROVEMENTS.md` — prioritized improvement backlog (portfolio review)
- `TAKEAWAYS.md` — portfolio retrospective (tech stack, architecture,
  what was learned)
- `pika-rag-project-plan.md` — original architecture/scope/build-order doc
- `docs/DEPLOYMENT.md` — step-by-step deploy runbook
- `docs/superpowers/plans/` and `docs/superpowers/specs/` — design docs
  and implementation plans behind each shipped feature

## How to re-orient fast

```bash
git log --oneline -10        # what shipped most recently
git status                   # anything in flight
pytest -q                    # confirm the suite still passes
```

<!-- STATUS_COMMIT: 0673b84 -->
<!-- This HTML comment is machine-read by a Stop hook (.claude/settings.json)
     that nags to refresh this file whenever HEAD moves past this hash.
     Update it to the current `git rev-parse --short HEAD` every time you
     update this file. -->
