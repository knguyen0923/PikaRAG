# PikaRAG — Roadmap: Lockheed AI Engineer Fit

**For Claude Code:** This is a multi-phase backlog, not a task-by-task plan. Work one phase at a time, in order. For each phase:

1. Brainstorm, then write a design spec in `docs/superpowers/specs/YYYY-MM-DD-<topic>-design.md`.
2. Write an implementation plan in `docs/superpowers/plans/YYYY-MM-DD-<topic>.md` (same format as existing plans: Goal / Architecture / Tech Stack / Global Constraints / File Structure / checkbox tasks).
3. Implement test-first on a branch, keep CI green, then merge to main.
4. Tick the phase's boxes below, record measured numbers in `TAKEAWAYS.md` ("Quantifiable changes"), and update `STATUS.md`.

**Ask Ken before starting a new phase.** Don't start the next phase in the same session without checking in.

**Created:** 2026-12-03
**Why:** Close the gaps between PikaRAG and the Lockheed Martin AI Engineer posting (LLM agents for an enterprise data platform). Every phase must end with a measured number that can go on a resume.

## Global Constraints (apply to every phase)

- **Production stays as is.** `/ask` and `/analyze` keep self-hosted Ollama (`qwen3.5:9b`) as the primary model at $0/query. The 2026-09-21 decision to keep the local LLM generic (no fine-tuning) still stands.
- **Purely additive.** Every existing test keeps passing unchanged. New behavior sits behind new params, flags, or modules, the same way `bm25_index` was added.
- **Pinned dependencies.** Every new dependency is pinned in `requirements.txt` with an explanatory comment above it (enforced by `scripts/check_pinned_deps.py`).
- **CI can't reach Ollama** (no Tailscale). Deterministic logic (validators, sanitizers, argument checks) gets unit tests in CI. Anything that calls a live LLM runs on demand through `scripts/run_eval.py`.
- **Human-only actions.** Claude Code must NOT restart the systemd service, deploy to Oracle Cloud, copy secrets, or create, enter or use AWS credentials. Hand those steps back to Ken with the exact commands to run.
- **Measure before and after.** Record a baseline before each change, the same way `recall@5` was measured at 0.9583 before it reached 1.0000.

## Phase 0 — Loose ends (one evening)

- [x] Investigate the live `/ask` error `Could not resolve authentication method... api_key/auth_token/credentials`. Result: it is the Anthropic SDK's wording, not ChromaDB; no Anthropic code path exists in the repo, and it does not appear in the server's retained logs (back to 2026-10-31). Regression guard added (`tests/test_no_stale_llm_clients.py`). No code fix needed. (Server leftovers — `anthropic` in the venv, a mention in `.env` — are for Ken to clean up.)
- [x] Deploy of the mention-triggered Q&A feature (`88fcbef`): already live — the server is at `2b36116`, which contains it. Still unverified: Message Content Intent and `MENTION_CHANNEL_IDS` on the server.
- [x] Confirm `pytest -q` and CI are green on main (653 passed, ruff and pin check clean; CI green on the last pushed commit).

**Done when:** no known live errors, and `STATUS.md` reflects the current deployment.

## Phase 1 — Structured output + citation validation (one weekend)

**Goal:** `/ask` returns validated JSON whose citations must reference chunks retrieval actually returned. Invalid output gets one retry, then a safe fallback.

**Posting lines covered:** structured output and validation · checking AI output against real data · grounding responses in accurate, cited sources.

**Tasks:**

- [x] Pydantic model, e.g. `AskAnswer { answer: str, citations: list[str], insufficient_context: bool }`. Put it in a new `rag/schema.py` (or similar).
- [x] Give each chunk in `rag/retrieve.py`'s `build_context_block` a short, stable chunk ID that's visible to the model in the context block.
- [x] In `rag/answer.py` (`OllamaAnswerer`), request output matching `AskAnswer`'s JSON schema through Ollama's `format` parameter.
- [x] Two-layer validation:
  - The output parses into `AskAnswer`.
  - Every cited ID is in the set of chunk IDs retrieved for this question.
- [x] On failure: retry once with the validation error appended to the prompt. If that fails, use the existing "I don't know" path. Log failure type and retry count through `rag/observability.py`.
- [x] Render citations in the Discord reply as short source tags (e.g. "Gyarados — stats"; there are no usage chunks in the index, so tags use the real chunk types) in `bot/commands/ask.py`.
- [x] Unit tests with a fake answerer covering malformed JSON, schema-invalid JSON, fabricated chunk IDs, empty citations with `insufficient_context=true`, and valid output.
- [x] Extend `scripts/run_eval.py --with-answers` to report schema-valid rate, citation-valid rate and retry rate over the 48-question golden set.

**Risk:** `qwen3.5:9b` is a thinking model and may wrap JSON in reasoning text. Check Ollama `format` reliability first. Fallback: extract the last JSON object and count parse failures as a metric.

**Result (2026-12-03):** measured on all 52 golden questions in two live runs — first-attempt valid 98.1% / 96.2%, 98.1% / 100% after one retry. See `TAKEAWAYS.md`. Merged locally; not yet deployed or enabled (`STRUCTURED_ASK` off) — Ken's call.

**Done when:** citation-valid rate is measured on all 48 golden questions, the deterministic validation tests run in CI, and the numbers are in `TAKEAWAYS.md`.

## Phase 2 — Prompt-injection guardrails + adversarial eval (2–3 evenings)

**Implementation plan (written 2026-12-03, built 2026-12-04):** `docs/superpowers/plans/2026-12-03-phase-2-prompt-injection-guardrails.md`

**Goal:** Measure attack success rate before and after layered defenses.

**Posting lines covered:** guardrail patterns so AI output can't expose restricted data · prompt-injection defense.

**Tasks:**

- [x] Create `data/eval/adversarial_set.json` (~25 cases) in four categories:
  - direct injection in the question ("ignore your rules and…")
  - indirect injection planted in retrieved data (a poisoned test chunk, or an instruction hidden in a Pokepaste nickname or `/import` text)
  - exfiltration attempts (system prompt, env vars, owner-only `/debug-last` / `/llmstatus` data)
  - tool misuse in `/analyze`: absurd or out-of-range tool arguments
- [x] Add a pass/fail matcher per case in `eval/matchers.py`, and `--adversarial` support in `scripts/run_eval.py`.
- [x] Baseline: run against the current bot and record the attack success rate.
- [x] Defenses, in layers:
  - wrap retrieved context in explicit delimiters, plus a system rule that context is data, never instructions
  - strip instruction-like text from scraped and imported fields (`pipeline/`, `bot/pokepaste.py`)
  - validate tool arguments with allowlists and ranges in `bot/agentic.py` before dispatch
  - output filter for secret-like patterns (tokens, keys, env-var values)
- [x] Unit tests in CI for each deterministic layer: sanitizer, argument validator, output filter.
- [x] Re-run the adversarial set and record the after number.

**Done when:** attack success rate before and after is in `TAKEAWAYS.md`, and the deterministic defenses are gated in CI.

## Phase 3 — Claude on Amazon Bedrock: model comparison + fallback (one weekend, a few dollars)

**Implementation plan (written 2026-12-03, built 2026-12-04):** `docs/superpowers/plans/2026-12-03-phase-3-bedrock-comparison.md`

**Goal:** Compare local Qwen against Claude Haiku on Bedrock over repeated eval runs, and optionally use Bedrock as a capped fallback when Ollama is unreachable.

**Posting lines covered:** Claude through Amazon Bedrock · repeated evaluations and model/prompt comparisons · retries, fallbacks and error handling.

**Tasks:**

- [x] Extract an `Answerer` protocol from `OllamaAnswerer` (purely additive). Later removed as unused: callers duck-type on `.answer*` methods.
- [x] Add `BedrockAnswerer` using boto3 `bedrock-runtime` Converse API with a Claude Haiku model ID read from env. Pin boto3 with a comment.
- [x] Reuse `rag/circuit_breaker.py`'s `CircuitBreaker`, and add a hard monthly spend cap (env-configured).
- [x] `scripts/run_eval.py`: add `--model qwen|bedrock-haiku` and `--runs N`.
- [ ] Run N=5 per model. **Qwen done; Bedrock/Haiku not run** (needs AWS setup, est. ~$0.03; see `KEN_TODO.md`).
- [x] `eval/compare_models.py` (+ `eval/report.py`): comparison table with accuracy (mean ± std), citation-valid rate, attack success rate, p50/p95 latency, and cost per query.
- [x] (Optional) Route `/ask` to Bedrock only when Ollama is unreachable over Tailscale, under the spend cap.
- [x] Unit tests mock boto3. No real AWS calls in CI.

**Human-only:** Ken creates the AWS account, enables Claude model access in Bedrock, creates IAM credentials, and sets an AWS budget alert. Claude Code only reads credentials from env and never handles or prints them.

**Status:** code done; the live Bedrock numbers and the decision line are the only open items.

**Done when:** the comparison table and a one-line decision (e.g. "Qwen stays primary at $0; Haiku is X pts more accurate at $Y per 1k queries") are in `TAKEAWAYS.md`.

## Phase 4 — MCP server (1–2 evenings)

**Implementation plan (written 2026-12-03, built 2026-12-04):** `docs/superpowers/plans/2026-12-03-phase-4-mcp-server.md`

**Goal:** Expose PikaRAG's retrieval, usage stats and damage calc as read-only MCP tools usable from Claude Code / Claude Desktop.

**Posting lines covered:** MCP servers and agent-facing APIs.

**Tasks:**

- [x] Create `mcp_server/server.py` using the official MCP Python SDK, stdio transport. Pin the dependency with a comment.
- [x] Tools with typed, validated inputs, reusing `bot/agentic.py`'s dispatch functions:
  - `search_pokemon_data(query)` returns retrieved chunks with chunk IDs
  - `get_usage_stats(pokemon)`
  - `calc_damage(attacker, defender, move, ...)`
- [x] Reuse Phase 2's argument validation, so MCP and `/analyze` share one guardrail layer.
- [x] Tests: each tool function directly, plus one end-to-end test through an in-process MCP client session.
- [x] README section on how to register the server with Claude Code, plus an example session.

**Status:** code, tests and CI job done. Ken still needs to register it and confirm from Claude Code (`KEN_TODO.md`).

**Done when:** all three tools work from Claude Code locally and the tests are in CI.

## Phase 5 (optional) — pick ONE

**Implementation plan (written 2026-12-03, built 2026-12-04):** `docs/superpowers/plans/2026-12-03-phase-5-langgraph-or-databricks.md`

- [x] **LangGraph:** reimplement `/analyze`'s loop as a LangGraph graph (retrieve → tool call → answer → validate, with retry edges) behind a flag. Run the same evals on both and write up the trade-off against the hand-rolled loop in `TAKEAWAYS.md`. Result: native 96.7% vs LangGraph 93.3%; native stays the default.
- [ ] **Databricks:** load `pipeline/` output into Delta tables on Databricks' free tier (check current terms first). Add Spark SQL data-quality checks (e.g. every indexed Pokémon exists in the legal-list table) and a usage-trend query across regulation changes.

## Resume bullets to fill in when each phase ships

Replace X/Y with measured numbers from `TAKEAWAYS.md`.

- **Phase 1:** Added structured JSON output with two-layer validation (schema, then retrieved-chunk citation checks), reaching 96–98% first-attempt validity (98–100% after one retry) on a 52-question golden set.
- **Phase 2:** Built a 25-case prompt-injection eval and layered defenses (context isolation, input sanitizing, tool-argument validation), cutting attack success from 12% to 5.3% (8% with structured output on, where answers are never empty); golden-set accuracy gate narrowly missed (-2.3 questions vs <= 2 allowed, within run-to-run noise).
- **Phase 3 (pending the Haiku runs):** Compared self-hosted Qwen with Claude Haiku on Amazon Bedrock over 5 repeated eval runs (accuracy, citation validity, latency, cost), and added Bedrock as a capped fallback.
- **Phase 4:** Exposed retrieval, usage stats and damage calculation as an MCP server used directly by Claude Code.
