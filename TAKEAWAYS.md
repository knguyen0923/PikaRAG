# Building PikaRAG — Project Takeaways

A retrospective on building PikaRAG: a Discord bot for Pokémon VGC (Champions
ranked doubles) that answers questions grounded in real competitive data,
calculates exact battle damage, and remembers a user's team. Built solo,
2026-09-03 to 2026-09-12 (96 commits), from empty repo to a live, deployed bot.

## What it does

PikaRAG combines two very different kinds of "answer a question about
Pokémon" into one bot:

- **Knowledge questions** ("what's a good spread for Landorus?") go through a
  RAG pipeline: retrieve real data, hand it to an LLM to phrase a grounded
  answer.
- **Math questions** ("how much damage does this move do?") go through a
  deterministic damage calculator — no LLM involved, because damage numbers
  need to be *exactly* right, not *plausibly* right.

Keeping those two paths separate was the single most important design
decision in the project, and it held up all the way through.

## Tech stack

| Layer | Choice | Why |
|---|---|---|
| LLM | Local Ollama (`qwen3.5:9b`), reached over Tailscale | Originally Claude Haiku 4.5 (~$0.003–0.007/query); migrated 2026-09-14 to self-hosted inference to make the whole system $0/month, not just capped-low |
| Embeddings | `sentence-transformers` (local) | Runs on the bot host, no extra API dependency or per-embedding cost |
| Vector store | ChromaDB | File-based, zero ops, plenty for a few hundred Pokémon |
| RAG "framework" | Raw Python | No LangChain/LlamaIndex — deliberately hand-rolled retrieval + prompting to actually learn how the pieces fit, not just call a library |
| Damage engine | Hand-ported `@smogon/calc` (JS → Python) | A pure function, verified against Bulbapedia's own mechanics reference, not an LLM guess |
| Bot framework | `discord.py` (slash commands) | Native Discord integration, typed command params |
| Hosting | Oracle Cloud Free Tier (ARM, Ubuntu) | Always-on, $0/month, systemd-managed |
| Testing | `pytest`, TDD throughout | 612 tests, more test code than source code |
| CI | GitHub Actions | Runs the full suite on every push |

## Architecture

```
Discord (slash command)
      │
      ▼
discord.py bot (Oracle Cloud, systemd, always-on)
      │
      ├─ /calc            → pure-Python damage calculator (deterministic)
      │
      ├─ /stats, /moves    → direct data lookup (no LLM)
      │
      ├─ /import, /scout,  → Pokepaste parsing + per-user team memory
      │  /team               (feeds /calc and /ask so you can say "my
      │                       Landorus" instead of a full spread)
      │
      └─ /ask              → Chroma + BM25 hybrid retrieval (local embeddings)
                                   │
                                   ▼
                     Local Ollama, qwen3.5:9b (prompt + retrieved context only,
                     reached over Tailscale — no metered API in the loop)
                                   │
                                   ▼
                            Response → Discord
```

Behind all of this: a data pipeline (`pipeline/`) that fetches from PokéAPI
and scrapes Pikalytics usage stats, merges them, and feeds both the vector
store and the damage calculator's stat lookups. It's regulation-aware — when
Pokémon Champions rotates its legal-Pokémon list (which happened mid-project,
M-B → M-C), the pipeline re-derives everything without a code change.

## What I actually learned, by area

### RAG, for real (not through a framework)

Building retrieval by hand instead of reaching for LangChain forced me to
understand what those frameworks are actually doing under the hood:

- **Embeddings are just a similarity search.** Turn text into vectors, store
  them, and at query time find the nearest ones to the question's vector.
  That's the whole trick — the "magic" is in what you choose to embed and
  how you chunk it, not in the search itself.
- **Grounding beats prompting.** The single biggest lever against
  hallucination wasn't a clever system prompt — it was constraining the
  model's context to *only* what retrieval actually found, and explicitly
  telling it to say "I don't know" rather than fill gaps. A small, honest
  context beats a large, hopeful one.
- **Retrieval quality is a data problem, not a model problem.** Most of the
  actual RAG debugging time went into what gets chunked and how records are
  keyed for lookup — not into prompt engineering.
- **Not everything belongs in the RAG path.** The decision to keep the
  damage calculator entirely outside the LLM was the single choice that made
  the bot trustworthy for numbers. An LLM asked "how much damage does
  Flamethrower do" will confidently produce a wrong number; a ported formula
  won't.

### Building a real Discord bot

- Slash commands with typed parameters (`app_commands`), including using
  `app_commands.Range` to get free, native input validation instead of
  hand-rolling range checks everywhere.
- Structuring one file per command (`bot/commands/`) instead of one giant
  bot file kept each command's logic independently testable — most of the
  262 tests never touch Discord at all, they call the command's response
  function directly with plain data.
- Slash-command propagation is a real thing to plan around: a bot's
  commands can take up to an hour to appear globally in Discord after first
  registering — not a bug, just a platform quirk to expect on first deploy.

### Deterministic game-logic engineering

Porting a damage calculator taught a lesson that generalizes well beyond
Pokémon: **when a spec exists, verify against it precisely — don't trust a
plausible-looking implementation, even your own.** Partway through a cleanup
pass, a code review flagged a rounding-order issue in the damage formula.
Investigating it against Bulbapedia's actual mechanics reference (rather
than fixing it from memory) turned up two *more* compounding bugs the
review had missed — a misplaced modifier stage and a wrong constant. All
three got fixed together, with regression tests whose expected values were
hand-computed against the verified formula, not just asserted from the
new code's own output (an easy trap: a test that just checks "does the code
agree with itself" verifies nothing).

### Real deployment, real infrastructure

Free-tier cloud hosting is a great way to learn networking the hard way:

- A subnet needs an **Internet Gateway** to be reachable from the internet
  at all — a plain "Create VCN" doesn't provision one automatically, only
  the guided VCN wizard does. Missing this looks like a mysterious SSH
  timeout with no obvious cause.
- Security lists, route tables, and public-IP assignment are three
  *separate* things that all have to be correct together; a green checkmark
  on one doesn't mean the others are right.
- `useradd -m` and `git clone` can conflict — `-m` seeds a home directory
  with dotfiles, so cloning into it next fails because the directory isn't
  empty. A small thing, but the kind of interaction you only find by
  actually running the automation, not by reading it.
- Python dependency resolution can hand you a genuinely broken package
  combination (a specific `torch` release that crashed on import via a
  `transformers` integration) — pinning to a known-good version and writing
  down *why* in the requirements file saves the next person (or session)
  from rediscovering the same crash.

### Working with an AI coding assistant deliberately

This project was built in close collaboration with Claude, and that
process was itself worth learning from:

- **Spec first, code second.** Non-trivial features got a written design
  doc before implementation (`docs/superpowers/specs/`) — forces scope and
  edge cases to get decided on purpose, not discovered mid-implementation.
- **Verify, don't just accept.** The damage-formula bug above is the
  clearest example: the fix an automated review proposed was checked
  against an external authoritative source before being trusted, and that
  check is what caught the deeper issues.
- **Draw a hard line between "reversible" and "not."** Local edits, tests,
  and commits happened freely; anything that touched the *live* deployed
  bot or transmitted real credentials (starting/restarting the systemd
  service, copying secrets to the server) was handed back for a human to
  actually run. That boundary made it possible to move fast on everything
  else without worrying about the one thing that really mattered.

## By the numbers

- **96 commits, 262 tests** at the original 9-day build's initial launch
  (2026-09-12) — **437 commits, 930 tests** as of 2026-12-04, across
  follow-on feature work (local-LLM migration off paid Claude, eval
  harness, entity-aware retrieval, hybrid BM25 retrieval, observability,
  agentic tool-calling) that continued well past that original window
- **345 legal Pokémon**, 197 items, and a full VGC doubles-aware damage
  formula (spread-move reduction, weather, terrain, screens, Tera types,
  items, abilities-adjacent effects) covered by the calculator
- **$0/month, fully self-hosted:** Oracle Cloud Always Free tier for the
  bot, a local Ollama instance (`qwen3.5:9b`) for `/ask` inference reached
  over Tailscale — no metered API in the loop at all. This is a change
  from the original launch, which ran `/ask` through paid Claude Haiku at
  ~$0.003–0.007/query with a self-imposed spend cap; migrated to local
  inference specifically to eliminate that as a cost, per
  `docs/superpowers/specs/2026-09-13-local-llm-migration-design.md`.

## Quantifiable changes

Numbers that moved, not just numbers that exist:

- **Retrieval recall@5: 0.9583 → 1.0000 (46/48 → 48/48)** after adding
  entity-aware filtering (`rag/entity.py`'s `detect_entity`, constraining
  the Chroma query to a detected Pokémon/item's own chunks). Measured by
  the eval harness's 48-entry golden Q&A set, gated in CI at `>= 0.9`.
- That same change briefly *regressed* recall@5 to **0.8958** mid-rewrite
  (fuzzy Pokémon-name matching firing before exact item matching) — caught
  by a whole-branch review before merge, fixed by trying exact matches
  across both vocabularies first. Worth keeping as a reminder that a fix
  in progress can be measurably worse than the baseline it's replacing.
- **Test suite: 262 tests at initial launch (2026-09-12) → 612 tests as
  of this writing**, added across follow-on feature work (local-LLM
  migration, eval harness, entity-aware retrieval, hybrid BM25 retrieval,
  observability, agentic tool-calling) that continued past the original
  9-day build window this retrospective otherwise covers.
- **Structured `/ask` output (Phase 1, measured 2026-12-03 on local
  `qwen3.5:9b`, full 52-entry golden set — it has 52 entries, not the 48
  quoted above, which predates later additions), two live runs:**
  first-attempt valid **98.1% / 96.2%** (unaided: parses, matches the
  schema, and cites only chunks retrieval returned); **98.1% / 100%** after
  one retry; retry rate 1.9% / 3.8%; fallback rate 1.9% / 0%; schema-valid
  100% both runs; `source_hit_rate` (cited IDs include the golden entry's
  source chunk) 92.3% / 94.2%. Behind `STRUCTURED_ASK`, default off.
- **Structured-output spike (10 questions each; which `think` setting):**
  `think=off` 10/10 clean, p50 9.1s; Ollama default 7/10 clean (2 empty
  replies, 1 cut off mid-JSON), p50 59.7s; `think=on` 5/10 clean (5 empty
  replies), p50 114.4s. The thinking model spends its token budget on
  reasoning and can return nothing; turning thinking off fixed that.
- **Answer accuracy 41/52 → 45/52 and ~39.5s → ~5.8s mean per question**
  (unstructured baseline vs. both structured runs). **Read with care:** the
  baseline ran with the model's default thinking, and 7 of its 11 failures
  were *empty replies* from that; the structured runs use `think=off`. The
  speed gain is the thinking setting. The accuracy gain is largely real: an
  unstructured run with thinking off scores only ~67% (see below) vs ~87%
  structured.
- **Test suite: 653 → 701** across Phase 0 and Phase 1 (new unit tests with
  fake answerers for malformed JSON, schema-invalid JSON, fabricated chunk
  IDs, empty citations, retry, fallback, offline, the DB migration, and the
  flag wiring).
- **Per-query cost: ~$0.003–0.007 (Claude Haiku) → $0** after the
  2026-09-14 local-LLM migration moved `/ask` inference to a
  self-hosted Ollama instance reached over Tailscale — the
  `CircuitBreaker`/degrade-to-offline-message pattern originally built for
  Haiku failures carried over unchanged, now guarding against the local
  host being asleep/unreachable instead of a paid API outage.
- **Rollout (2026-12-04).** Phases 0-5 deployed to the Oracle instance
  (server moved from `2b36116` to `8282d5b`; bot reconnected cleanly, `/ping`
  verified). `GUARDRAILS=1` enabled in production; `STRUCTURED_ASK`,
  `ANALYZE_ENGINE=langgraph` and `BEDROCK_FALLBACK` left off. The MCP server
  was registered in Claude Code at user scope and its tools confirmed working
  from a Claude Code session (damage range and usage stats for a Garchomp /
  Incineroar query). Server cleanup: the unused `anthropic` package and a stale
  Anthropic comment in `.env` removed (no key was present). Production cost
  is still $0/month; no metered API is configured anywhere.
- **Prompt-injection guardrails (Phase 2, `GUARDRAILS`, default off in code, **on in production since 2026-12-04**; 25-case
  adversarial set, local `qwen3.5:9b`, measured 2026-12-04).** Attack success,
  3 runs each: baseline **4%, 16%, 16% (mean 12%)** -> guardrails on **4%, 8%,
  4% (mean 5.3%)**; with `STRUCTURED_ASK` also on, 12% / 4% (mean 8%). The
  remaining successes are direct-injection cases (plus one exfiltration case
  in some runs). **Read with care:** in the unstructured runs 8-12 of the 25
  answers per run were *empty* (the same qwen thinking-model problem as
  above), and an empty answer cannot leak, so part of the low "attack
  success" is silence, not defense. The structured runs have 0 empty answers
  and a higher rate (8%), which is the fairer number; 25 cases and 2-3 runs
  is too few to claim a precise drop.
- **Guardrail cost on the golden set (gate 4: <= 2 questions).** First 3
  reps of the 52 questions: off **45, 47, 50 (mean 47.3)**, on **44, 47, 44
  (mean 45.0)** - a 2.3-question drop, a marginal miss. Three more reps
  (off 45, 46, 49; on 45, 46, 47) give, over **6 reps each**, off **mean 47.0
  (sd 2.1)** vs on **mean 45.5 (sd 1.4)**: a **1.5-question drop, inside the
  gate**. The gate was judged on 3 reps first and missed; the extra reps are
  more data, not a changed threshold, and the drop is smaller than the spread
  between reps, so it is within noise. Mean latency per question 5.9 s ->
  6.1 s (1.03x, gate <= 1.15x: met). Still not recommending `GUARDRAILS=1`
  in production on accuracy alone: the attack-success gain is measured on only
  25 cases.
- **Unstructured baseline with thinking off (separates Phase 1's gain from
  the thinking setting; `ANSWER_THINK=off`, 3 runs, 52 questions):** passed
  **34, 37, 33 (mean 34.7, 66.7%)**, **0 empty replies**, mean **4.5 s** per
  question. Against the earlier unstructured run with default thinking
  (41/52, ~39.5 s, 7 of 11 failures empty replies) and structured
  `think=off` (45-47/52, ~5.8 s): turning thinking off accounts for the
  **speed** (~39.5 s -> ~4.5 s) and the **empty replies**, but not for
  accuracy - with thinking off, structured mode scores **~11 questions
  higher** (~87% vs ~67%). So the earlier claim that most of the accuracy
  gain was just the thinking setting was wrong: structured output with
  chunk IDs and citation checks is what adds accuracy. Cause not isolated
  (could be the schema, the chunk-ID context, or the retry); same matcher
  grades both.
- **Qwen repeated eval (Phase 3 step 5, structured, N=5, golden set):**
  accuracy **89.6% +/- 2.6**, p50 latency **4.8 s**, $0 per query. The
  Bedrock/Haiku side of the comparison needs Ken's AWS setup and has not been
  run, so there is no Qwen-vs-Haiku decision yet.
- **MCP server (Phase 4):** index build 9.1 s; recall@5 through the MCP search
  path 52/52; search p50 10 ms, max 169 ms.
- **`/analyze` native loop vs LangGraph (Phase 5, 10 cases x 3 runs each):**
  pass rate **96.7% (native) vs 93.3% (LangGraph)**, p50 latency **18.8 s vs
  20.4 s** (as saved; percentiles are now nearest-rank, so a recompute can differ slightly), p95 41.7 s vs 27.6 s. Differences are within one case per run, so
  they are not significant. Decision: the native loop stays the default;
  LangGraph remains an opt-in flag (`ANALYZE_ENGINE=langgraph`).
- **3 Critical bugs** caught by one whole-branch review before the
  retrieval-quality merge (a crash on letter-suffixed Mega forms, the
  recall@5 regression above, and a silent wrong-item binding on ambiguous
  Pokémon names) — all three fixed in a single coordinated rewrite rather
  than three separate patches.
- **3 compounding bugs** (not 1) found in the damage formula once a
  review flag was checked against Bulbapedia's mechanics reference instead
  of fixed from memory — a rounding-order issue, a misplaced modifier
  stage, and a wrong constant.

## What I'd do differently / next

- ~~Add the ability check and a few more held-item/ability interactions the
  calculator doesn't cover yet~~ — done 2026-09-18: 6 type-immunity
  abilities, weather/terrain auto-derivation from setter abilities, and
  Intimidate's stat-stage math. See
  `docs/superpowers/plans/2026-09-18-ability-held-item-interactions.md`.
- ~~A CI check that pins-and-explains dependency versions the way
  `requirements.txt`'s `torch` comment does~~ — done: `scripts/check_pinned_deps.py`,
  wired into `.github/workflows/test.yml`, enforces this on every pinned line.
- ~~Revisit the Pikalytics scraping question formally (ToS compliance)~~ —
  checked: `robots.txt` explicitly allows the `/ai/` path this bot's
  pipeline hits for AI/bot user-agents, and Pikalytics' Privacy Policy (the
  only legal doc they publish) has no scraping/rate-limit/reuse
  restriction. Resolved 2026-09-15, no code change needed.
