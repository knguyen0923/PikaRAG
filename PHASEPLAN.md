# Phase 0 + Phase 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** (Phase 0) Close the loose ends — root-cause the live `/ask` auth error and ship the undeployed bot commits. (Phase 1) Make `/ask` return schema-validated JSON whose citations must reference chunks retrieval actually returned, with one retry and a safe fallback, and measure it on the 48-question golden set.

**Architecture:** Purely additive. A new `rag/schema.py` (Pydantic `AskAnswer`) and `rag/structured.py` (extract → validate → retry → fallback loop) sit between `bot/commands/ask.py` and a new `OllamaAnswerer.answer_structured()` method that uses Ollama's `format` parameter. Everything is behind a `structured` param (default `False`) and a `STRUCTURED_ASK` env flag (default off), so the existing `/ask`, `/analyze` and chat paths are byte-identical until Ken flips the flag. Chunk IDs already exist in the index (`Gyarados-stats`, `item-Leftovers`); they just aren't shown to the model yet.

**Tech Stack:** Python 3.9 (CI version!), Pydantic 2.x (new direct pin), Ollama `/api/chat` `format` param, SQLite (observability), pytest, ruff.

**Spec:** `ROADMAP.md` (Phase 0 and Phase 1 sections). This file is the combined design + implementation plan; per `ROADMAP.md` a separate spec doc is not needed because the user asked for the plan to live here.

## Global Constraints

Copied from `ROADMAP.md`, plus constraints found while reading the code:

- Production keeps self-hosted Ollama `qwen3.5:9b` at $0/query. No fine-tuning (2026-09-21 decision).
- Purely additive: every existing test passes **unchanged**. New tests are added, never edited. New behavior sits behind new params/flags/modules (same pattern as `bm25_index`).
- Every new dependency is `==`-pinned in `requirements.txt` with a comment on the line directly above (`scripts/check_pinned_deps.py` enforces this).
- CI has no Ollama access. Deterministic logic gets CI unit tests; live-model checks run on demand via `scripts/run_eval.py` / `scripts/check_structured_output.py`.
- **Human-only actions (Ken):** deploying to Oracle, `git pull`/`pip install` on the server, restarting `pikarag-bot.service`, editing `/opt/pikarag/.env`, flipping `STRUCTURED_ASK`. Claude may do **read-only** inspection of production (e.g. `journalctl` reads) but must never write there. This also overrides the older auto-deploy memory (`pikarag_auto_deploy_bot_changes`): the org rule "never write to production" and `ROADMAP.md` both win. Hand Ken exact commands instead.
- **CI runs Python 3.9.** No `X | None` unions, no `match`, no `list[str]` in *Pydantic field annotations* (use `typing.List`/`Optional`). Plain `list[dict]` in function signatures is already used in this repo and is fine.
- Ruff rules are `E4, E7, E9, F` — keep imports used, no bare `except:`/lambda assignment.
- Measure before and after: record the unstructured baseline **before** touching the answer path.
- Commit trailer on every commit: `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.
- Merge finished branches to `main` locally without the finishing menu (saved preference). Don't start Phase 2 without checking in with Ken.

## Findings from reading the code (these change the roadmap's assumptions)

1. **The "ChromaDB auth error" is probably not Chroma.** `Could not resolve authentication method. Expected either api_key or auth_token to be set...` is the wording of the **Anthropic SDK**. A grep of project source finds no `anthropic` import anywhere (only the local `.venv` has the package; it's not in `requirements.txt`), and git history shows the Anthropic path was removed during the 2026-09-14 local-LLM migration (`IMPROVEMENTS.md` line 37 mentions the dead `ANTHROPIC_API_KEY` path being removed; commit `594e69f` closed the key revocation). Leading hypothesis: the log line is **stale**, from before the Haiku → Ollama migration (or from a not-yet-updated process). Phase 0 verifies this from timestamps before changing any code. `STATUS.md`'s "looks like a ChromaDB client auth error" is a guess and should be corrected.
2. **Chunk IDs already exist and are stable**: `{name}-stats`, `{name}-moveset`, `item-{name}` (`rag/embed.py`). Task 1.2 only needs to *show* them to the model, not invent them.
3. **There are no "usage" chunks.** Pikalytics usage reaches the bot via `/analyze`'s tool, not the vector index. The roadmap's example tag "Landorus — usage, Pikalytics" can't occur on `/ask`; real tags look like `Landorus — stats`, `Landorus — moveset`, `Leftovers — item`.
4. **Team context has no chunk ID.** `/ask` prepends the user's stored teams as `extra_context` (`bot/commands/ask.py`). Citations need a reserved ID for it (`team-context`) or the model would be forced to cite nothing when it answers from the team.
5. **Observability schema migration is required.** `rag/observability.py` uses `CREATE TABLE IF NOT EXISTS`, which will not add columns to the existing `data/observability.db` on the Oracle box. New columns need a guarded `ALTER TABLE`.
6. **`CircuitBreaker` only proxies `.answer()`.** The new `answer_structured` must also go through the breaker or the offline-protection is lost for structured mode.
7. **`gate_fired` is derived from `answer == GATE_MESSAGE`** in `bot/main.py`. If the structured fallback reuses `GATE_MESSAGE` as the "I don't know" text, it would be miscounted as a confidence-gate hit; the log must carry a distinct `structured_status`.
8. **`main` is 2 commits ahead of `origin/main`** (the ROADMAP/STATUS commits). Pushing is outward-facing — ask Ken first (Phase 0, Task 0.4).
9. **Hard-to-verify risk:** `qwen3.5:9b` is a thinking model; `format` + thinking can behave differently across Ollama versions. Task 1.1 is a spike that settles `think` on/off and `num_predict` before any code depends on it.

## Assumptions made (no input needed; flag if wrong)

- Structured mode ships **default off** behind `STRUCTURED_ASK=1`. Ken flips it after reading the eval numbers.
- Empty `citations` with `insufficient_context=false` is treated as a **citation failure** (an ungrounded answer). Empty citations with `insufficient_context=true` is valid.
- On double failure the user sees the existing `GATE_MESSAGE` ("I don't have solid information on that.").
- Headline metric = **first-attempt** (unaided) validity; post-retry validity is reported alongside it.

## File Structure

| File | Action | Responsibility |
|---|---|---|
| `tests/test_no_stale_llm_clients.py` | Create | Phase 0 regression guard: no Anthropic import/dep/env needed on the `/ask` path |
| `STATUS.md`, `RESUME.md`, `ROADMAP.md`, `docs/DEPLOYMENT.md`, `.env.example` | Modify | Doc/state updates |
| `rag/schema.py` | Create | `AskAnswer` Pydantic model + JSON-schema helper |
| `rag/structured.py` | Create | `extract_json_object`, `validate_answer`, `answer_validated`, `StructuredResult`, constants |
| `rag/answer.py` | Modify | `STRUCTURED_SYSTEM_PROMPT`, `OllamaAnswerer.answer_structured()` |
| `rag/circuit_breaker.py` | Modify | Guard `answer_structured` with the same state machine as `answer` |
| `rag/retrieve.py` | Modify | `with_chunk_ids` param on `build_context_block` |
| `bot/commands/ask.py` | Modify | `structured` param, team-context ID, citation source tags |
| `bot/main.py` | Modify | `STRUCTURED_ASK` flag plumbing, log new fields, fix `gate_fired` |
| `bot/commands/debug.py` | Modify | Show structured status in `/debug-last` when present |
| `rag/observability.py` | Modify | Guarded column migration + new optional log fields |
| `scripts/check_structured_output.py` | Create | Live spike: format-param reliability on the real model |
| `scripts/run_eval.py` | Modify | `--structured`, structured metrics in output |
| `eval/metrics.py` | Modify | `summarize_structured()` |
| `requirements.txt` | Modify | Pin `pydantic` |
| `tests/test_rag_schema.py`, `tests/test_rag_structured.py` | Create | Unit tests |
| `tests/test_rag_answer.py`, `test_rag_circuit_breaker.py`, `test_rag_retrieve.py`, `test_bot_ask.py`, `test_rag_observability.py`, `test_run_eval.py`, `test_eval_metrics.py`, `test_bot_main.py`, `test_bot_debug.py` | Append tests only | Coverage for modified modules |
| `TAKEAWAYS.md` | Modify | Measured numbers under "Quantifiable changes" |

Test command used throughout: `.venv/bin/python -m pytest -q` (the repo venv; fall back to `python -m pytest -q`).

---

# PHASE 0 — Loose ends (≈ 1 evening, 2–3 h)

### Task 0.1: Diagnose the live auth error (read-only)

**Files:** none changed. Output: a short finding noted in `STATUS.md` (Task 0.5).

- [ ] **Step 1: Confirm the repo has no Anthropic code path**

Run:
```bash
cd /Users/knguyen/VSC/PikaRAG/PikaRAG
git grep -niE "anthropic|api_key|auth_token" -- ':!notebooks' ':!docs' ':!ROADMAP.md' ':!PHASEPLAN.md' ':!IMPROVEMENTS.md' ':!STATUS.md'
grep -niE "anthropic" requirements.txt
```
Expected: no output from either command (note `git grep` ignores `.venv`).

- [ ] **Step 2: Read the production log, read-only, and date the error**

Run (read-only; this prints log lines, not secrets):
```bash
ssh -i ~/.ssh/pikarag-oci.key ubuntu@193.122.155.20 \
  "sudo journalctl -u pikarag-bot.service --no-pager | grep -n -B4 -A14 'Could not resolve authentication'"
```
Record: the timestamp(s) of every occurrence and whether the surrounding traceback names a file in `/opt/pikarag` (and which one).

- [ ] **Step 3: Check what the server is actually running (read-only)**

```bash
ssh -i ~/.ssh/pikarag-oci.key ubuntu@193.122.155.20 \
  "cd /opt/pikarag && git log -1 --format='%h %cd' && .venv/bin/pip list 2>/dev/null | grep -i -E 'anthropic|chromadb' ; grep -l -i anthropic .env /etc/systemd/system/pikarag-bot.service 2>/dev/null; echo done"
```
(`grep -l` prints only file names, never values.) Also find the migration date locally: `git log --oneline --grep='local LLM\|Ollama' | tail -3`.

- [ ] **Step 4: Decide using this table**

| Observation | Conclusion | Next |
|---|---|---|
| All occurrences predate the migration deploy (2026-09-14) and none after | Stale log line | Close as non-issue; do Task 0.2 guard + 0.5 docs correction |
| Occurrences after migration, traceback in `/opt/pikarag/...` | Real code path still exists on the server | Compare server `git log -1` to local; if the server is behind, it's an old checkout → Ken deploys (Task 0.4) and re-checks; if not behind, find the import and fix with a regression test (TDD) |
| Occurrences after migration, traceback in `chromadb` | Genuine Chroma auth issue | Capture the full traceback, reproduce with `chromadb.PersistentClient` + the server's env, fix with a regression test |

Stop and tell Ken if the result is the last two rows — that changes Phase 0's size.

### Task 0.2: Regression guard (always do this, regardless of 0.1's outcome)

**Files:**
- Create: `tests/test_no_stale_llm_clients.py`

- [ ] **Step 1: Write the test**

```python
import os
import re
import subprocess
from pathlib import Path

import chromadb
import pytest

from bot.main import _build_answerer
from rag.embed import SentenceTransformerEmbedder
from rag.store import ChromaIndex

ROOT = Path(__file__).resolve().parent.parent
SOURCE_DIRS = ["bot", "rag", "pipeline", "scripts", "eval", "damage_calc"]
_IMPORT_RE = re.compile(r"^\s*(import|from)\s+anthropic\b", re.MULTILINE)


def test_no_project_source_imports_the_anthropic_sdk():
    offenders = []
    for directory in SOURCE_DIRS:
        for path in (ROOT / directory).rglob("*.py"):
            if _IMPORT_RE.search(path.read_text()):
                offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []


def test_requirements_do_not_pin_the_anthropic_sdk():
    requirements = (ROOT / "requirements.txt").read_text().lower()
    assert "anthropic" not in requirements


def test_answerer_needs_only_the_llm_host_not_any_api_key(monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CHROMA_API_KEY", "CHROMA_SERVER_AUTHN_CREDENTIALS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LLM_HOST", "100.64.0.1:11434")

    answerer = _build_answerer()

    assert answerer.model


class _TinyModel:
    def encode(self, texts):
        return [[0.0, 1.0, 2.0] for _ in texts]


def test_chroma_index_builds_and_queries_with_no_credentials_in_the_environment(monkeypatch):
    for name in list(os.environ):
        if "CHROMA" in name or "ANTHROPIC" in name:
            monkeypatch.delenv(name, raising=False)
    index = ChromaIndex(embedder=SentenceTransformerEmbedder(model=_TinyModel()), client=chromadb.Client())
    index.build([{
        "name": "Gyarados", "types": ["Water", "Flying"],
        "base_stats": {"hp": 95, "attack": 125, "defense": 79, "sp_attack": 60, "sp_defense": 100, "speed": 81},
        "abilities": ["Intimidate"], "learnset": ["Waterfall"],
    }])

    matches = index.query("How bulky is Gyarados?", n_results=1)

    assert matches[0]["id"].startswith("Gyarados")


@pytest.mark.skipif(not (ROOT / ".git").exists(), reason="needs a git checkout")
def test_git_history_has_no_tracked_env_file():
    tracked = subprocess.run(["git", "ls-files", ".env"], cwd=ROOT, capture_output=True, text=True).stdout
    assert tracked.strip() == ""
```

- [ ] **Step 2: Run it**

Run: `.venv/bin/python -m pytest tests/test_no_stale_llm_clients.py -v`
Expected: PASS (these guard the *absence* of a bug; if any fails, that failure is the root cause — fix it with the smallest change, then re-run). If `chromadb.Client()` collections collide, pass a unique `collection_name` (ChromaIndex already uses a uuid default).

- [ ] **Step 3: Commit**

```bash
git add tests/test_no_stale_llm_clients.py
git commit -m "test: guard against a stale Anthropic/Chroma-auth code path on /ask

Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"
```

### Task 0.3: Confirm green on main

- [ ] **Step 1:** Run all three locally:
```bash
.venv/bin/python -m pytest -q
.venv/bin/ruff check .
.venv/bin/python scripts/check_pinned_deps.py
```
Expected: all pass (STATUS.md claims 648 tests; the real count is whatever pytest prints — use that number going forward).
- [ ] **Step 2:** Check CI on the last pushed commit: `gh run list --branch main --limit 3`. Expected: latest run `success`. If failing, fix before anything else.

### Task 0.4: Prepare the deploy (Ken executes)

Pending bot-runtime commits not yet on the server (per STATUS.md): `88fcbef` (mention-triggered Q&A) and `5c43eb0` (presence). Verify what the server has first.

- [ ] **Step 1 (Claude, needs Ken's OK):** `git push origin main` — outward-facing, so ask first. Then confirm CI on the pushed head: `gh run watch`.
- [ ] **Step 2 (Claude, read-only):** `ssh -i ~/.ssh/pikarag-oci.key ubuntu@193.122.155.20 "cd /opt/pikarag && git log -1 --oneline"` and compare with `git log --oneline -8` to list exactly which commits are missing.
- [ ] **Step 3 (Ken, Discord Developer Portal):** If enabling mention Q&A, confirm **Message Content Intent** is on (Bot → Privileged Gateway Intents). Without it the feature silently receives empty content.
- [ ] **Step 4 (Ken, on the server):** edit `/opt/pikarag/.env` to add `MENTION_CHANNEL_IDS=<comma-separated channel IDs>` (leave blank to keep the feature off).
- [ ] **Step 5 (Ken, deploy):**
```bash
ssh -i ~/.ssh/pikarag-oci.key ubuntu@193.122.155.20
sudo -u pikarag bash -c 'cd /opt/pikarag && git pull && .venv/bin/pip install -q -r requirements.txt'
sudo systemctl restart pikarag-bot.service
sudo journalctl -u pikarag-bot.service -n 30 --no-pager
```
Expected: clean gateway connect, no traceback, bot shows online "Playing /ask".
- [ ] **Step 6 (Ken, smoke test):** in a mention channel send `@PikaRAG what's Gyarados's base HP?` → one-off answer. Run `/ask` once → normal answer. Then Claude re-reads the log (read-only) for new errors, including the original auth message.
- [ ] **Rollback (Ken):** `sudo -u pikarag git -C /opt/pikarag reset --hard <previous-hash> && sudo systemctl restart pikarag-bot.service`.

### Task 0.5: Update docs and tick Phase 0

**Files:** `STATUS.md`, `RESUME.md`, `ROADMAP.md`

- [ ] **Step 1:** In `STATUS.md`, replace the "Also noted but not yet investigated" paragraph and the "Needs investigation" bullet with the Task 0.1 finding (what it was, how it was verified). Correct the "ChromaDB" guess. Record the deploy state (which commit the server is on) once Ken confirms. Update the test count to the real one.
- [ ] **Step 2:** Tick the three Phase 0 boxes in `ROADMAP.md`. Set `RESUME.md` to "nothing in progress" (or the exact in-flight state if paused).
- [ ] **Step 3:** Update `STATUS.md`'s "Last updated"/`STATUS_COMMIT` marker to `git rev-parse --short HEAD` after the final commit, and commit:
```bash
git add STATUS.md RESUME.md ROADMAP.md
git commit -m "docs: close out Phase 0 (auth error diagnosis, deploy state)

Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"
```

**Phase 0 done when:** the auth error has a documented root cause and a regression guard, the server runs current `main` (confirmed by Ken), pytest/ruff/CI are green, and STATUS.md matches reality.

---

# PHASE 1 — Structured output + citation validation (≈ 10–16 h)

Work on a branch: `git switch -c feat/structured-ask`.

### Task 1.0: Baseline (before any code change)

- [ ] **Step 1:** With the MacBook Ollama host reachable over Tailscale and `LLM_HOST`, `LLM_TIMEOUT=90` exported:
```bash
.venv/bin/python scripts/run_eval.py --with-answers --output data/eval/results/baseline-unstructured.json
```
- [ ] **Step 2:** Record `passed/48`, plus median latency if easy (`time` the run / 48). This is the "before" number. Keep the JSON out of git (`data/eval/results/` — check `.gitignore`; add it if not ignored).

### Task 1.1: Spike — does `format` work on qwen3.5:9b?

**Files:** Create `scripts/check_structured_output.py`

- [ ] **Step 1: Write the script**

```python
"""On-demand check: does Ollama's `format` parameter return clean, schema-
valid JSON from the live model? Not run in CI (no Ollama access).

Usage: LLM_HOST=<tailscale-ip>:11434 python scripts/check_structured_output.py [--think on|off] [--limit 10]
"""
import argparse
import json
import os
import time
from pathlib import Path

import requests

from rag.schema import AskAnswer
from rag.structured import extract_json_object

GOLDEN_SET_PATH = Path("data/eval/golden_set.json")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--think", choices=["on", "off", "default"], default="default")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--num-predict", type=int, default=2048)
    args = parser.parse_args()

    host = os.environ["LLM_HOST"]
    model = os.environ.get("LLM_MODEL", "qwen3.5:9b")
    golden = json.loads(GOLDEN_SET_PATH.read_text())[: args.limit]
    schema = AskAnswer.model_json_schema()

    clean = extracted = failed = 0
    latencies = []
    for entry in golden:
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": "Reply with a JSON object: answer, citations (list of strings), insufficient_context (bool)."},
                {"role": "user", "content": entry["question"]},
            ],
            "stream": False,
            "format": schema,
            "options": {"num_predict": args.num_predict},
        }
        if args.think != "default":
            payload["think"] = args.think == "on"
        start = time.monotonic()
        response = requests.post(f"http://{host}/api/chat", json=payload, timeout=float(os.environ.get("LLM_TIMEOUT", "90")))
        latencies.append(time.monotonic() - start)
        content = response.json()["message"]["content"]
        try:
            AskAnswer.model_validate(json.loads(content))
            clean += 1
        except (json.JSONDecodeError, ValueError):
            extracted_obj = extract_json_object(content)
            if extracted_obj is not None:
                extracted += 1
            else:
                failed += 1
                print(f"UNPARSEABLE: {content[:200]!r}")

    latencies.sort()
    print(f"think={args.think} clean={clean} needs-extraction={extracted} unparseable={failed} "
          f"of {len(golden)}; p50={latencies[len(latencies)//2]:.1f}s max={latencies[-1]:.1f}s")


if __name__ == "__main__":
    main()
```
(It depends on Tasks 1.3/1.4 modules; write the script now but run it after Task 1.4 Step 3, or temporarily stub the import. Simplest order: do Tasks 1.3 → 1.4 first, then this step's run.)

- [ ] **Step 2: Run and decide** — three runs: `--think default`, `--think off`, `--think on`. Pick the setting with 0 unparseable and the best clean rate; ties → `off` (faster). Record the table of results in the Task 1.4 commit message and in `TAKEAWAYS.md`. Set `STRUCTURED_THINK` (Task 1.4) and `STRUCTURED_NUM_PREDICT` accordingly.
- [ ] **Step 3: Contingency** — if unparseable > 0 with every setting, the `extract_json_object` fallback (already built into Task 1.3) is the mitigation; keep counting `parse` failures as a metric. If it's > 20%, stop and tell Ken before continuing.
- [ ] **Step 4: Commit** `scripts/check_structured_output.py`.

### Task 1.2: Pin Pydantic and write `AskAnswer`

**Files:** Modify `requirements.txt`; Create `rag/schema.py`, `tests/test_rag_schema.py`

- [ ] **Step 1: Failing test** — `tests/test_rag_schema.py`

```python
import pytest
from pydantic import ValidationError

from rag.schema import AskAnswer


def test_valid_answer_parses():
    parsed = AskAnswer.model_validate(
        {"answer": "95 base HP.", "citations": ["Gyarados-stats"], "insufficient_context": False}
    )
    assert parsed.citations == ["Gyarados-stats"]


def test_insufficient_context_defaults_to_false_and_citations_to_empty():
    parsed = AskAnswer.model_validate({"answer": "x"})
    assert parsed.insufficient_context is False
    assert parsed.citations == []


def test_missing_answer_is_rejected():
    with pytest.raises(ValidationError):
        AskAnswer.model_validate({"citations": []})


def test_empty_answer_is_rejected():
    with pytest.raises(ValidationError):
        AskAnswer.model_validate({"answer": ""})


def test_wrong_citation_type_is_rejected():
    with pytest.raises(ValidationError):
        AskAnswer.model_validate({"answer": "x", "citations": "Gyarados-stats"})


def test_json_schema_lists_the_three_fields():
    schema = AskAnswer.model_json_schema()
    assert set(schema["properties"]) == {"answer", "citations", "insufficient_context"}
```
Run: `.venv/bin/python -m pytest tests/test_rag_schema.py -v` → Expected FAIL (module missing).

- [ ] **Step 2: Implement** — `rag/schema.py`

```python
from typing import List

from pydantic import BaseModel, Field


class AskAnswer(BaseModel):
    """The JSON shape the model must return for a structured /ask answer.

    citations are chunk IDs exactly as shown in the context block (e.g.
    "Gyarados-stats", "item-Leftovers"); rag/structured.py checks every one
    against the chunks retrieval actually returned for the question."""

    answer: str = Field(min_length=1)
    citations: List[str] = Field(default_factory=list)
    insufficient_context: bool = False
```
- [ ] **Step 3: Pin** — append to `requirements.txt` (the pin comment must be the line directly above):
```
# Added for structured /ask output (rag/schema.py); chromadb already pulls
# in pydantic 2.x transitively, so this pins the version the project is
# built and tested against now that it is imported directly.
pydantic==2.10.3
```
(Version = the one in the repo venv; confirm with `.venv/bin/pip show pydantic` and use that exact version if different. Pydantic 2.x supports Python 3.9.)
- [ ] **Step 4:** Run the schema tests + `.venv/bin/python scripts/check_pinned_deps.py` → PASS.
- [ ] **Step 5: Commit** `feat: add AskAnswer schema and pin pydantic`.

### Task 1.3: Validation core — `rag/structured.py`

**Files:** Create `rag/structured.py`, `tests/test_rag_structured.py`

**Interfaces — Produces:**
- `FAILURE_PARSE = "parse"`, `FAILURE_SCHEMA = "schema"`, `FAILURE_CITATION = "citation"`
- `class AnswerValidationError(Exception)` with `.kind: str`, `.message: str`
- `extract_json_object(raw: str) -> Optional[dict]`
- `validate_answer(raw: str, allowed_ids: set) -> AskAnswer` (raises `AnswerValidationError`)
- `@dataclass StructuredResult(answer: Optional[AskAnswer], status: str, retry_count: int, failure_kinds: List[str])`; `status ∈ {"ok","retried_ok","fallback","offline"}`
- `answer_validated(answerer, question: str, context_text: str, allowed_ids: set, max_retries: int = 1) -> StructuredResult`; the answerer must expose `answer_structured(question, context_block, feedback=None) -> str`.

- [ ] **Step 1: Failing tests** — `tests/test_rag_structured.py` (the five roadmap cases + extraction + retry/fallback/offline)

```python
import json

import pytest

from rag.answer import OFFLINE_MESSAGE
from rag.structured import (
    FAILURE_CITATION,
    FAILURE_PARSE,
    FAILURE_SCHEMA,
    AnswerValidationError,
    answer_validated,
    extract_json_object,
    validate_answer,
)

ALLOWED = {"Gyarados-stats", "Gyarados-moveset"}


def _reply(answer="95 base HP.", citations=("Gyarados-stats",), insufficient=False):
    return json.dumps({"answer": answer, "citations": list(citations), "insufficient_context": insufficient})


# --- extract_json_object ---
def test_extract_returns_the_object_from_clean_json():
    assert extract_json_object('{"a": 1}') == {"a": 1}


def test_extract_takes_the_last_object_when_reasoning_text_comes_first():
    raw = 'Let me think {not json} ... final: {"answer": "x", "citations": []}'
    assert extract_json_object(raw) == {"answer": "x", "citations": []}


def test_extract_returns_the_outer_object_not_a_nested_one():
    assert extract_json_object('{"a": {"b": 1}}') == {"a": {"b": 1}}


def test_extract_returns_none_when_there_is_no_json():
    assert extract_json_object("I think the answer is 95.") is None


# --- validate_answer: the five roadmap cases ---
def test_valid_output_passes():
    parsed = validate_answer(_reply(), ALLOWED)
    assert parsed.answer == "95 base HP."


def test_malformed_json_is_a_parse_failure():
    with pytest.raises(AnswerValidationError) as exc:
        validate_answer("{not json", ALLOWED)
    assert exc.value.kind == FAILURE_PARSE


def test_schema_invalid_json_is_a_schema_failure():
    with pytest.raises(AnswerValidationError) as exc:
        validate_answer(json.dumps({"citations": ["Gyarados-stats"]}), ALLOWED)
    assert exc.value.kind == FAILURE_SCHEMA


def test_fabricated_chunk_id_is_a_citation_failure_naming_the_bad_id():
    with pytest.raises(AnswerValidationError) as exc:
        validate_answer(_reply(citations=("Gyarados-stats", "Mewtwo-stats")), ALLOWED)
    assert exc.value.kind == FAILURE_CITATION
    assert "Mewtwo-stats" in exc.value.message


def test_empty_citations_with_insufficient_context_true_is_valid():
    parsed = validate_answer(_reply(answer="I don't know.", citations=(), insufficient=True), ALLOWED)
    assert parsed.insufficient_context is True


def test_empty_citations_with_insufficient_context_false_is_a_citation_failure():
    with pytest.raises(AnswerValidationError) as exc:
        validate_answer(_reply(citations=()), ALLOWED)
    assert exc.value.kind == FAILURE_CITATION


def test_json_wrapped_in_reasoning_text_is_still_accepted():
    parsed = validate_answer("Thinking...\n" + _reply(), ALLOWED)
    assert parsed.citations == ["Gyarados-stats"]


# --- answer_validated: retry / fallback / offline ---
class _FakeAnswerer:
    def __init__(self, replies):
        self._replies = list(replies)
        self.calls = []

    def answer_structured(self, question, context_block, feedback=None):
        self.calls.append(feedback)
        return self._replies.pop(0)


def test_valid_first_attempt_has_status_ok_and_no_retry():
    result = answer_validated(_FakeAnswerer([_reply()]), "q", "ctx", ALLOWED)
    assert (result.status, result.retry_count, result.failure_kinds) == ("ok", 0, [])


def test_invalid_then_valid_retries_once_with_the_error_as_feedback():
    answerer = _FakeAnswerer([_reply(citations=("Fake-stats",)), _reply()])
    result = answer_validated(answerer, "q", "ctx", ALLOWED)
    assert result.status == "retried_ok"
    assert result.retry_count == 1
    assert result.failure_kinds == [FAILURE_CITATION]
    assert answerer.calls[0] is None
    assert "Fake-stats" in answerer.calls[1]


def test_two_invalid_replies_fall_back_without_a_third_call():
    answerer = _FakeAnswerer(["garbage", "still garbage"])
    result = answer_validated(answerer, "q", "ctx", ALLOWED)
    assert result.status == "fallback"
    assert result.answer is None
    assert result.failure_kinds == [FAILURE_PARSE, FAILURE_PARSE]
    assert len(answerer.calls) == 2


def test_offline_message_short_circuits_with_no_retry():
    answerer = _FakeAnswerer([OFFLINE_MESSAGE])
    result = answer_validated(answerer, "q", "ctx", ALLOWED)
    assert result.status == "offline"
    assert len(answerer.calls) == 1
```
Run → FAIL (module missing).

- [ ] **Step 2: Implement** — `rag/structured.py`

```python
import json
from dataclasses import dataclass, field
from typing import List, Optional

from pydantic import ValidationError

from rag.answer import OFFLINE_MESSAGE
from rag.schema import AskAnswer

FAILURE_PARSE = "parse"
FAILURE_SCHEMA = "schema"
FAILURE_CITATION = "citation"

STATUS_OK = "ok"
STATUS_RETRIED_OK = "retried_ok"
STATUS_FALLBACK = "fallback"
STATUS_OFFLINE = "offline"

# Reserved citation ID for the user's stored-team context that /ask prepends
# to the retrieved chunks (it has no chunk of its own).
TEAM_CONTEXT_ID = "team-context"


class AnswerValidationError(Exception):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind
        self.message = message


@dataclass
class StructuredResult:
    answer: Optional[AskAnswer]
    status: str
    retry_count: int
    failure_kinds: List[str] = field(default_factory=list)


def extract_json_object(raw: str) -> Optional[dict]:
    """Return the last top-level JSON object found in `raw`, or None.

    A thinking model may emit reasoning text around the JSON even with
    Ollama's `format` constraint, so scan for '{' and try to decode an
    object from each position, skipping past a successful decode so a
    nested object is never mistaken for the outer one."""
    decoder = json.JSONDecoder()
    last = None
    i = 0
    while i < len(raw):
        if raw[i] == "{":
            try:
                obj, end = decoder.raw_decode(raw, i)
            except json.JSONDecodeError:
                i += 1
                continue
            if isinstance(obj, dict):
                last = obj
            i = end
        else:
            i += 1
    return last


def validate_answer(raw: str, allowed_ids: set) -> AskAnswer:
    """Two-layer validation: (1) the output parses into AskAnswer; (2) every
    cited ID is one of the chunk IDs retrieval returned for this question.
    An answer with no citations is only acceptable when the model says the
    context was insufficient."""
    data = extract_json_object(raw)
    if data is None:
        raise AnswerValidationError(FAILURE_PARSE, "Your reply was not a valid JSON object.")
    try:
        parsed = AskAnswer.model_validate(data)
    except ValidationError as e:
        raise AnswerValidationError(
            FAILURE_SCHEMA, f"Your JSON did not match the required shape: {e.errors()[0]['msg']}."
        )
    unknown = [c for c in parsed.citations if c not in allowed_ids]
    if unknown:
        raise AnswerValidationError(
            FAILURE_CITATION,
            f"You cited IDs that are not in the context: {unknown}. Valid IDs: {sorted(allowed_ids)}.",
        )
    if not parsed.citations and not parsed.insufficient_context:
        raise AnswerValidationError(
            FAILURE_CITATION,
            "Cite at least one context ID, or set insufficient_context to true if the context lacks the answer.",
        )
    return parsed


def answer_validated(
    answerer, question: str, context_text: str, allowed_ids: set, max_retries: int = 1
) -> StructuredResult:
    feedback = None
    kinds: List[str] = []
    for attempt in range(max_retries + 1):
        raw = answerer.answer_structured(question, context_text, feedback=feedback)
        if raw == OFFLINE_MESSAGE:
            return StructuredResult(None, STATUS_OFFLINE, attempt, kinds)
        try:
            parsed = validate_answer(raw, allowed_ids)
        except AnswerValidationError as e:
            kinds.append(e.kind)
            feedback = e.message
            continue
        return StructuredResult(parsed, STATUS_OK if attempt == 0 else STATUS_RETRIED_OK, attempt, kinds)
    return StructuredResult(None, STATUS_FALLBACK, max_retries, kinds)
```
- [ ] **Step 3:** Run `.venv/bin/python -m pytest tests/test_rag_structured.py -v` → all PASS. Run `ruff check .`.
- [ ] **Step 4: Commit** `feat: add structured-answer validation with retry and fallback`.

### Task 1.4: `OllamaAnswerer.answer_structured` + circuit breaker

**Files:** Modify `rag/answer.py`, `rag/circuit_breaker.py`; append tests to `tests/test_rag_answer.py`, `tests/test_rag_circuit_breaker.py`

- [ ] **Step 1: Failing tests** — append to `tests/test_rag_answer.py` (reuse its existing `_FakeOllamaClient`):

```python
def test_answer_structured_sends_the_askanswer_json_schema_as_format():
    client = _FakeOllamaClient(response_json={"message": {"content": '{"answer": "x"}'}})
    answerer = OllamaAnswerer(host="h:11434", client=client)

    result = answerer.answer_structured("Q?", "[Gyarados-stats] text")

    assert result == '{"answer": "x"}'
    sent = client.calls[0]["json"]
    assert sent["format"]["properties"].keys() >= {"answer", "citations", "insufficient_context"}
    assert "[Gyarados-stats] text" in sent["messages"][1]["content"]


def test_answer_structured_appends_retry_feedback_to_the_user_message():
    client = _FakeOllamaClient(response_json={"message": {"content": "{}"}})
    answerer = OllamaAnswerer(host="h:11434", client=client)

    answerer.answer_structured("Q?", "ctx", feedback="You cited IDs that are not in the context: ['X'].")

    assert "You cited IDs that are not in the context" in client.calls[0]["json"]["messages"][1]["content"]


def test_answer_structured_returns_the_offline_message_on_a_network_failure():
    client = _FakeOllamaClient(exception=requests.ConnectionError("down"))
    answerer = OllamaAnswerer(host="h:11434", client=client)

    assert answerer.answer_structured("Q?", "ctx") == OFFLINE_MESSAGE
```
Append to `tests/test_rag_circuit_breaker.py` (mirror that file's existing fake-wrapped-answerer helpers; if it has `_FakeAnswerer` with `.answer`, add a sibling with `.answer_structured`):

```python
class _FakeStructuredAnswerer:
    def __init__(self, results):
        self._results = list(results)

    def answer_structured(self, question, context_block, feedback=None):
        return self._results.pop(0)


def test_answer_structured_opens_the_breaker_after_repeated_offline_results():
    breaker = CircuitBreaker(_FakeStructuredAnswerer([OFFLINE_MESSAGE] * 3), failure_threshold=3)
    for _ in range(3):
        breaker.answer_structured("q", "ctx")
    assert breaker.state == "open"
    assert breaker.answer_structured("q", "ctx") == OFFLINE_MESSAGE


def test_answer_structured_passes_through_a_normal_result_and_stays_closed():
    breaker = CircuitBreaker(_FakeStructuredAnswerer(['{"answer": "x"}']))
    assert breaker.answer_structured("q", "ctx") == '{"answer": "x"}'
    assert breaker.state == "closed"
```
(Add the needed imports at the top of that file only if missing: `from rag.answer import OFFLINE_MESSAGE`, `from rag.circuit_breaker import CircuitBreaker`.) Run → FAIL.

- [ ] **Step 2: Implement `answer_structured`** in `rag/answer.py`. Add after `TOOLS_SYSTEM_PROMPT`:

```python
STRUCTURED_SYSTEM_PROMPT = (
    "You are a Pokemon VGC doubles assistant. Answer using only the provided "
    "context. Each context passage starts with an ID in square brackets. "
    "Reply with one JSON object with keys: answer (string), citations (list "
    "of the exact IDs, without brackets, of the passages you used), and "
    "insufficient_context (true only if the context does not contain the "
    "answer). If the context lacks the answer, set insufficient_context to "
    "true, citations to [], and say you don't know in answer. Never cite an "
    "ID that does not appear in the context."
)

# Set from the on-demand check in scripts/check_structured_output.py (Task
# 1.1): whether to let the thinking model think before the constrained JSON,
# and how many tokens to allow. Update both from the measured results.
STRUCTURED_THINK = False
STRUCTURED_NUM_PREDICT = 2048
```
and a method on `OllamaAnswerer` (place after `answer`; add `from rag.schema import AskAnswer` at the top of the file — no circular import: schema imports only pydantic):

```python
    def answer_structured(self, question: str, context_block: str, feedback: Optional[str] = None) -> str:
        """Like answer(), but asks Ollama to constrain the reply to AskAnswer's
        JSON schema via the `format` parameter and returns the raw content
        string for rag/structured.py to validate. `feedback`, when given, is
        the validation error from a rejected first attempt."""
        user_content = f"Context:\n{context_block}\n\nQuestion: {question}"
        if feedback:
            user_content += f"\n\nYour previous reply was rejected: {feedback} Reply again with corrected JSON."
        try:
            response = self._client.post(
                f"http://{self._host}/api/chat",
                json={
                    "model": self._model,
                    "messages": [
                        {"role": "system", "content": STRUCTURED_SYSTEM_PROMPT},
                        {"role": "user", "content": user_content},
                    ],
                    "stream": False,
                    "format": AskAnswer.model_json_schema(),
                    "think": STRUCTURED_THINK,
                    "options": {"num_predict": STRUCTURED_NUM_PREDICT},
                },
                timeout=self._timeout,
            )
            response.raise_for_status()
            return response.json()["message"]["content"]
        except (requests.RequestException, KeyError, TypeError) as e:
            print(f"OllamaAnswerer call failed: {e!r}")
            return OFFLINE_MESSAGE
```
(If Task 1.1 showed `think` must be omitted for your Ollama version, drop that key; don't guess — follow the measured result.)

- [ ] **Step 3: Circuit breaker** — in `rag/circuit_breaker.py` extract the state-machine body of `answer` into a helper and reuse it, leaving `answer`'s behavior identical:

```python
    def answer(self, question: str, context_block: str) -> str:
        return self._guarded(lambda: self._wrapped.answer(question, context_block))

    def answer_structured(self, question: str, context_block: str, feedback=None) -> str:
        return self._guarded(lambda: self._wrapped.answer_structured(question, context_block, feedback=feedback))

    def _guarded(self, call) -> str:
        effective_state = self.state
        if effective_state == OPEN:
            return OFFLINE_MESSAGE

        result = call()
        # ... the existing if/else bookkeeping block, unchanged, from "if result == OFFLINE_MESSAGE:" through "return result"
```
(Ruff `E731` only flags *assigned* lambdas; passing one inline is fine.)

- [ ] **Step 4:** Run `.venv/bin/python -m pytest tests/test_rag_answer.py tests/test_rag_circuit_breaker.py -v` → ALL PASS, including every pre-existing test.
- [ ] **Step 5:** Now run the Task 1.1 spike (3 settings), set `STRUCTURED_THINK`/`STRUCTURED_NUM_PREDICT` from the result.
- [ ] **Step 6: Commit** `feat: add OllamaAnswerer.answer_structured and breaker passthrough`.

### Task 1.5: Show chunk IDs in the context block

**Files:** Modify `rag/retrieve.py`; append to `tests/test_rag_retrieve.py`

- [ ] **Step 1: Failing tests** (use that file's existing fake-index helper, or define a minimal one):

```python
class _IdIndex:
    def query(self, text, n_results=5, where=None):
        return [{"id": "Gyarados-stats", "text": "Gyarados base HP: 95.",
                 "metadata": {"pokemon": "Gyarados", "chunk_type": "stats"}, "distance": 0.4}][:n_results]


def test_with_chunk_ids_prefixes_each_chunk_with_its_id():
    context = build_context_block(_IdIndex(), "How bulky is Gyarados?", with_chunk_ids=True)
    assert context["text"] == "[Gyarados-stats] Gyarados base HP: 95."


def test_default_context_text_is_unchanged_without_chunk_ids():
    context = build_context_block(_IdIndex(), "How bulky is Gyarados?")
    assert context["text"] == "Gyarados base HP: 95."
```
- [ ] **Step 2: Implement** — add `with_chunk_ids: bool = False` as the last parameter of `build_context_block` and replace the `"text"` line:

```python
    if with_chunk_ids:
        text = "\n".join(f"[{match['id']}] {match['text']}" for match in matches)
    else:
        text = "\n".join(match["text"] for match in matches)
    return {
        "text": text,
        ...
```
- [ ] **Step 3:** Run `.venv/bin/python -m pytest tests/test_rag_retrieve.py tests/test_eval_retrieval.py -v` → PASS (the existing recall@5 gate must be untouched).
- [ ] **Step 4: Commit** `feat: optionally prefix retrieved chunks with their IDs`.

### Task 1.6: Wire structured mode into `ask_response`

**Files:** Modify `bot/commands/ask.py`; append to `tests/test_bot_ask.py`

**Interfaces — Consumes:** `answer_validated`, `StructuredResult`, `TEAM_CONTEXT_ID`, `STATUS_*` from `rag/structured.py`. **Produces:** `ask_response(..., structured: bool = False)` and `ask_response_async(..., structured: bool = False)`; in structured mode the result dict additionally has `"structured": True`, `"citations": list[str]`, `"structured_status": str`, `"retry_count": int`, `"failure_kinds": list[str]`.

- [ ] **Step 1: Failing tests** — append to `tests/test_bot_ask.py` (reuses its `_FakeIndex`, `_CLOSE_MATCH`):

```python
import json

from bot.commands.ask import GATE_MESSAGE


class _StructuredAnswerer:
    def __init__(self, replies):
        self._replies = list(replies)
        self.calls = []

    def answer_structured(self, question, context_block, feedback=None):
        self.calls.append({"context": context_block, "feedback": feedback})
        return self._replies.pop(0)


def _json(answer="Gyarados has 95 base HP.", citations=("Gyarados-stats",), insufficient=False):
    return json.dumps({"answer": answer, "citations": list(citations), "insufficient_context": insufficient})


def test_structured_ask_returns_the_validated_answer_with_cited_sources_only():
    answerer = _StructuredAnswerer([_json()])
    result = ask_response(_FakeIndex([_CLOSE_MATCH]), answerer, "How bulky is Gyarados?", structured=True)

    assert result["answer"] == "Gyarados has 95 base HP."
    assert result["citations"] == ["Gyarados-stats"]
    assert result["sources"] == [{"name": "Gyarados", "chunk_type": "stats"}]
    assert result["structured_status"] == "ok"
    assert "[Gyarados-stats] Gyarados base HP: 95." in answerer.calls[0]["context"]


def test_structured_ask_retries_once_after_a_fabricated_citation():
    answerer = _StructuredAnswerer([_json(citations=("Mewtwo-stats",)), _json()])
    result = ask_response(_FakeIndex([_CLOSE_MATCH]), answerer, "How bulky is Gyarados?", structured=True)

    assert result["structured_status"] == "retried_ok"
    assert result["retry_count"] == 1
    assert "Mewtwo-stats" in answerer.calls[1]["feedback"]


def test_structured_ask_falls_back_to_the_gate_message_after_two_bad_replies():
    answerer = _StructuredAnswerer(["nope", "nope again"])
    result = ask_response(_FakeIndex([_CLOSE_MATCH]), answerer, "How bulky is Gyarados?", structured=True)

    assert result["answer"] == GATE_MESSAGE
    assert result["sources"] == []
    assert result["structured_status"] == "fallback"
    assert result["failure_kinds"] == ["parse", "parse"]


def test_structured_ask_passes_the_offline_message_through():
    answerer = _StructuredAnswerer([OFFLINE_MESSAGE])
    result = ask_response(_FakeIndex([_CLOSE_MATCH]), answerer, "How bulky is Gyarados?", structured=True)

    assert result["answer"] == OFFLINE_MESSAGE
    assert result["structured_status"] == "offline"


def test_structured_ask_with_insufficient_context_returns_the_models_answer_and_no_sources():
    answerer = _StructuredAnswerer([_json(answer="I don't know.", citations=(), insufficient=True)])
    result = ask_response(_FakeIndex([_CLOSE_MATCH]), answerer, "How bulky is Gyarados?", structured=True)

    assert result["answer"] == "I don't know."
    assert result["sources"] == []


def test_structured_ask_accepts_a_team_context_citation_when_extra_context_is_given():
    answerer = _StructuredAnswerer([_json(answer="Your Gyarados is Jolly.", citations=("team-context",))])
    result = ask_response(
        _FakeIndex([_CLOSE_MATCH]), answerer, "What nature is my Gyarados?",
        extra_context="Your team:\n- Gyarados -- Jolly", structured=True,
    )

    assert result["structured_status"] == "ok"
    assert result["sources"] == [{"name": "Your team", "chunk_type": "team"}]


def test_structured_ask_is_still_gated_on_distance_without_calling_the_model():
    far = dict(_CLOSE_MATCH, distance=2.0)
    answerer = _StructuredAnswerer([])
    result = ask_response(_FakeIndex([far]), answerer, "Capital of France?", structured=True)

    assert result["answer"] == GATE_MESSAGE
    assert answerer.calls == []


def test_format_ask_response_renders_structured_sources_as_short_tags():
    text = format_ask_response({
        "answer": "95 base HP.", "structured": True,
        "sources": [{"name": "Gyarados", "chunk_type": "stats"}, {"name": "Your team", "chunk_type": "team"}],
    })
    assert text == "95 base HP.\n\nSources: Gyarados — stats, Your team"


def test_format_ask_response_is_unchanged_for_unstructured_results():
    text = format_ask_response({"answer": "a", "sources": [{"name": "Gyarados", "chunk_type": "stats"}]})
    assert text == "a\n\nSources: Gyarados (stats)"
```
Run → FAIL.

- [ ] **Step 2: Implement** in `bot/commands/ask.py`:

(a) imports: `from rag.structured import STATUS_FALLBACK, STATUS_OFFLINE, TEAM_CONTEXT_ID, answer_validated`.

(b) tag formatting — replace `_format_sources`/`format_ask_response` with:

```python
def _format_sources(sources: list) -> str:
    return ", ".join(f"{s['name']} ({s['chunk_type']})" for s in sources)


def _source_tag(source: dict) -> str:
    if source["chunk_type"] == "team":
        return source["name"]
    return f"{source['name']} — {source['chunk_type']}"


def format_ask_response(result: dict) -> str:
    if not result["sources"]:
        return result["answer"]
    if result.get("structured"):
        return f"{result['answer']}\n\nSources: {', '.join(_source_tag(s) for s in result['sources'])}"
    return f"{result['answer']}\n\nSources: {_format_sources(result['sources'])}"
```

(c) `ask_response`: add `structured: bool = False` as the last parameter; pass `with_chunk_ids=structured` into `build_context_block(...)`. After the gate block, branch before the existing `answerer.answer(...)` call:

```python
    if structured:
        return _structured_response(answerer, question, context, extra_context)
```
and add the helper above `ask_response`:

```python
def _structured_response(answerer, question: str, context: dict, extra_context: Optional[str]) -> dict:
    allowed_ids = {chunk["id"] for chunk in context["retrieved_chunks"]}
    context_text = context["text"]
    if extra_context:
        context_text = f"[{TEAM_CONTEXT_ID}] {extra_context}\n\n{context_text}"
        allowed_ids.add(TEAM_CONTEXT_ID)

    outcome = answer_validated(answerer, question, context_text, allowed_ids)

    base = {
        "structured": True,
        "retrieved_chunks": context["retrieved_chunks"],
        "best_distance": context["best_distance"],
        "structured_status": outcome.status,
        "retry_count": outcome.retry_count,
        "failure_kinds": outcome.failure_kinds,
        "citations": [],
        "sources": [],
    }
    if outcome.status == STATUS_OFFLINE:
        return {**base, "answer": OFFLINE_MESSAGE}
    if outcome.status == STATUS_FALLBACK:
        return {**base, "answer": GATE_MESSAGE}

    source_by_id = {
        chunk["id"]: source for chunk, source in zip(context["retrieved_chunks"], context["sources"])
    }
    source_by_id[TEAM_CONTEXT_ID] = {"name": "Your team", "chunk_type": "team"}
    cited = outcome.answer.citations
    sources = [source_by_id[c] for c in cited if c in source_by_id]
    return {**base, "answer": outcome.answer.answer, "citations": cited, "sources": sources}
```
(`{**a, ...}` works on 3.9.) Note: `zip(retrieved_chunks, sources)` is positionally aligned — both are built from the same `matches` list in `build_context_block`.

(d) `ask_response_async`: add `structured: bool = False` last param and append `structured` to the `asyncio.to_thread(...)` positional args.

- [ ] **Step 3:** Run `.venv/bin/python -m pytest tests/test_bot_ask.py tests/test_bot_agentic.py tests/test_bot_conversation.py -v` → ALL PASS (agentic/conversation call `ask_response_async` without the new param).
- [ ] **Step 4: Commit** `feat: structured /ask path with validated citations and source tags`.

### Task 1.7: Observability — migration + new fields

**Files:** Modify `rag/observability.py`, `bot/commands/debug.py`; append to `tests/test_rag_observability.py`, `tests/test_bot_debug.py`

- [ ] **Step 1: Failing tests** — append to `tests/test_rag_observability.py`:

```python
import sqlite3


def _old_schema_db(path):
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE ask_log (id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT NOT NULL, "
        "question TEXT NOT NULL, retrieved_chunks TEXT NOT NULL, sources TEXT, best_distance REAL, "
        "gate_fired INTEGER NOT NULL, answer TEXT, degraded INTEGER NOT NULL, latency_ms INTEGER NOT NULL)"
    )
    conn.commit()
    conn.close()


def test_log_ask_migrates_an_existing_database_that_lacks_the_structured_columns(tmp_path):
    db_path = str(tmp_path / "old.db")
    _old_schema_db(db_path)

    log_ask(
        timestamp="2026-12-03T00:00:00+00:00", question="q", retrieved_chunks=[], sources=[],
        best_distance=0.4, gate_fired=False, answer="a", degraded=False, latency_ms=5,
        structured_status="retried_ok", retry_count=1, failure_kinds=["citation"], db_path=db_path,
    )
    row = get_last_ask_log(db_path=db_path)

    assert row["structured_status"] == "retried_ok"
    assert row["retry_count"] == 1
    assert row["failure_kinds"] == ["citation"]


def test_log_ask_without_structured_fields_reads_back_nones(tmp_path):
    db_path = str(tmp_path / "plain.db")
    log_ask(
        timestamp="t", question="q", retrieved_chunks=[], sources=[], best_distance=None,
        gate_fired=True, answer="a", degraded=False, latency_ms=1, db_path=db_path,
    )
    row = get_last_ask_log(db_path=db_path)

    assert row["structured_status"] is None
    assert row["retry_count"] is None
    assert row["failure_kinds"] == []
```
- [ ] **Step 2: Implement.** In `rag/observability.py`:
  - add `import` nothing new; extend `_connect`:

```python
_MIGRATION_COLUMNS = (
    ("structured_status", "TEXT"),
    ("retry_count", "INTEGER"),
    ("failure_kinds", "TEXT"),
)


def _connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.execute(_CREATE_TABLE_SQL)
    existing = {row[1] for row in conn.execute("PRAGMA table_info(ask_log)")}
    for name, sql_type in _MIGRATION_COLUMNS:
        if name not in existing:
            conn.execute(f"ALTER TABLE ask_log ADD COLUMN {name} {sql_type}")
    return conn
```
  - `log_ask`: add keyword params **after `latency_ms`, before `db_path`** — but `db_path` has a default and `conftest.py` patches `log_ask.__defaults__` to `(test_db_path,)`. **Critical:** adding defaulted params changes `__defaults__`' length and would break that patch. So add the new params *after* `db_path` as `structured_status: Optional[str] = None, retry_count: Optional[int] = None, failure_kinds: Optional[list] = None`, and **update nothing in conftest** — then `__defaults__` becomes a 4-tuple `(db_path, None, None, None)` and the existing `monkeypatch.setattr(..., "__defaults__", (test_db_path,))` would leave the new params *without* defaults → `TypeError`. To avoid editing the existing fixture, make the new fields keyword-only: `def log_ask(..., db_path: str = DEFAULT_DB_PATH, *, structured_status=None, retry_count=None, failure_kinds=None)`. Keyword-only defaults live in `__kwdefaults__`, not `__defaults__`, so the fixture is unaffected. Verify with the existing suite.
  - INSERT gains the three columns (`json.dumps(failure_kinds) if failure_kinds is not None else None`).
  - `get_last_ask_log`: SELECT the three extra columns; add `"structured_status": row[9], "retry_count": row[10], "failure_kinds": json.loads(row[11]) if row[11] else []`.
- [ ] **Step 3:** `/debug-last` — in `format_debug_last`, after building the string, append (only when `row.get("structured_status")`): `\n**Structured:** {status} (retries: {n}, failures: {kinds})`. Add a test in `tests/test_bot_debug.py` for both presence and absence (existing rows without the key must render exactly as before).
- [ ] **Step 4:** Run `.venv/bin/python -m pytest tests/test_rag_observability.py tests/test_bot_debug.py tests/test_bot_stats_summary.py -v` → ALL PASS.
- [ ] **Step 5: Commit** `feat: log structured-output status and retries (with DB column migration)`.

### Task 1.8: Flag plumbing in `bot/main.py`

**Files:** Modify `bot/main.py`, `.env.example`, `docs/DEPLOYMENT.md`; append to `tests/test_bot_main.py`

- [ ] **Step 1: Failing test** — add to `tests/test_bot_main.py`, modeled on its existing `/ask` command tests (read them first and copy their harness): build the client with `structured_ask=True`, a fake `answerer` exposing `answer_structured`, invoke `/ask`, assert the sent embed text contains `Sources: Gyarados — stats`; and a second test that with `structured_ask=False` (default) the existing `.answer()` path is used and the response is unchanged.
- [ ] **Step 2: Implement:**
  - `build_client(...)`: add `structured_ask: bool = False` as the last parameter.
  - In `/ask`: pass `structured=structured_ask` to `ask_response_async`. Log the new fields: `structured_status=result.get("structured_status"), retry_count=result.get("retry_count"), failure_kinds=result.get("failure_kinds")`.
  - Fix finding 7: `gate_fired=result["answer"] == GATE_MESSAGE and result.get("structured_status") != "fallback"`.
  - `main()`: `structured_ask=os.environ.get("STRUCTURED_ASK") == "1"`.
  - `.env.example`: document `STRUCTURED_ASK` (default off; `1` = validated JSON answers with citations; fallback behavior; needs a restart).
  - `docs/DEPLOYMENT.md` section 6: one paragraph on the flag and the rollback (unset it + restart).
- [ ] **Step 3:** Run the full suite `.venv/bin/python -m pytest -q` → ALL PASS.
- [ ] **Step 4: Commit** `feat: STRUCTURED_ASK flag wires structured answers into /ask`.

### Task 1.9: Eval metrics and `--structured`

**Files:** Modify `eval/metrics.py`, `scripts/run_eval.py`; append to `tests/test_eval_metrics.py`, `tests/test_run_eval.py`

Metric definitions (state these in the code docstring so the numbers are reproducible):
- `schema_valid_rate` = share of questions whose **first attempt** was not a parse/schema failure.
- `citation_valid_rate` = among first attempts that were schema-valid, the share with valid citations (i.e. no failure at all).
- `first_attempt_valid_rate` = share with `structured_status == "ok"` (the headline, unaided number).
- `final_valid_rate` = share with status `ok` or `retried_ok`.
- `retry_rate` = share with `retry_count > 0`; `fallback_rate` = share with status `fallback`.
- `source_hit_rate` = share where the cited IDs include the golden entry's `source_chunk_id` (grounding, not just validity).
- Offline questions are excluded from every denominator and counted separately.

- [ ] **Step 1: Failing tests** — `tests/test_eval_metrics.py`:

```python
from eval.metrics import summarize_structured


def _r(status, kinds=(), retries=0, offline=False, cited=(), source="X-stats"):
    return {"structured_status": status, "failure_kinds": list(kinds), "retry_count": retries,
            "offline": offline, "citations": list(cited), "source_chunk_id": source}


def test_summarize_structured_computes_the_headline_rates():
    results = [
        _r("ok", cited=("X-stats",)),
        _r("retried_ok", kinds=("citation",), retries=1, cited=("X-stats",)),
        _r("fallback", kinds=("parse", "parse"), retries=1),
        _r("ok", offline=True),
    ]
    s = summarize_structured(results)

    assert s["answered"] == 3
    assert s["offline"] == 1
    assert s["first_attempt_valid_rate"] == 1 / 3
    assert s["final_valid_rate"] == 2 / 3
    assert s["retry_rate"] == 2 / 3
    assert s["fallback_rate"] == 1 / 3
    assert s["schema_valid_rate"] == 2 / 3
    assert s["citation_valid_rate"] == 1 / 2
    assert s["source_hit_rate"] == 2 / 3


def test_summarize_structured_handles_no_answered_questions():
    s = summarize_structured([_r("ok", offline=True)])
    assert s["answered"] == 0
    assert s["first_attempt_valid_rate"] == 0.0
```
- [ ] **Step 2: Implement** in `eval/metrics.py` (read the file first and keep its existing function untouched):

```python
def _rate(numerator: int, denominator: int) -> float:
    return numerator / denominator if denominator else 0.0


def summarize_structured(results: list) -> dict:
    answered = [r for r in results if not r.get("offline")]
    first_kind = lambda r: r["failure_kinds"][0] if r["failure_kinds"] else None  # noqa: E731
    schema_valid = [r for r in answered if first_kind(r) not in ("parse", "schema")]
    n = len(answered)
    return {
        "answered": n,
        "offline": len(results) - n,
        "first_attempt_valid_rate": _rate(sum(r["structured_status"] == "ok" for r in answered), n),
        "final_valid_rate": _rate(sum(r["structured_status"] in ("ok", "retried_ok") for r in answered), n),
        "retry_rate": _rate(sum(r["retry_count"] > 0 for r in answered), n),
        "fallback_rate": _rate(sum(r["structured_status"] == "fallback" for r in answered), n),
        "schema_valid_rate": _rate(len(schema_valid), n),
        "citation_valid_rate": _rate(sum(first_kind(r) is None for r in schema_valid), len(schema_valid)),
        "source_hit_rate": _rate(sum(bool(r.get("source_chunk_id")) and r["source_chunk_id"] in r["citations"] for r in answered), n),
    }
```
(Use a `def first_kind` instead of the assigned lambda if you prefer; either passes ruff, the `noqa` covers E731 which isn't even selected.)

- [ ] **Step 3: `run_answer_quality`** — add `structured: bool = False`; pass `structured=structured` to `ask_response`; keep the call returning the full dict (currently it takes `["answer"]` only — change to `result = ask_response(...)`; `actual = result["answer"]`). When `structured`, add to each row: `structured_status`, `retry_count`, `failure_kinds`, `citations`, `source_chunk_id` (from `entry.get("source_chunk_id")`). Test in `tests/test_run_eval.py` with a fake answerer exposing `answer_structured` (and the existing `_FakeIndex`), asserting the extra fields are present only in structured mode and the existing results shape is unchanged without it.
- [ ] **Step 4: CLI** — add `--structured` (store_true; error if combined with `--model finetuned`); in `main()` for the `rag` branch call `run_answer_quality(..., structured=args.structured)`; after `print_report`, if structured print the `summarize_structured` block, one `key: value` per line (rates as `{:.1%}`).
- [ ] **Step 5:** Run the full suite + `ruff check .` → PASS.
- [ ] **Step 6: Commit** `feat: eval harness reports structured-output validity and retry rates`.

### Task 1.10: Live measurement (human-assisted — needs the Ollama host)

- [ ] **Step 1:** MacBook Ollama reachable; `LLM_HOST`, `LLM_TIMEOUT=90` set.
- [ ] **Step 2:** Run structured eval **twice** (variance check) and compare to the Task 1.0 baseline:
```bash
.venv/bin/python scripts/run_eval.py --with-answers --structured --output data/eval/results/structured-run1.json
.venv/bin/python scripts/run_eval.py --with-answers --structured --output data/eval/results/structured-run2.json
```
- [ ] **Step 3: Acceptance gates** (stop and tell Ken if any fail; don't tune silently):
  - `final_valid_rate >= 0.95`
  - answer accuracy (passed/48) is within 2 questions of the baseline (structured mode must not make answers worse)
  - `fallback_rate <= 0.05`
  - median latency not more than ~1.5× baseline (a retry roughly doubles one call; flag if the median rises more)
- [ ] **Step 4:** If a gate fails, the common levers, in order: the `STRUCTURED_THINK` setting, the system prompt wording, `STRUCTURED_NUM_PREDICT`. Re-run Task 1.1's check after any change.

### Task 1.11: Record, review, merge

- [ ] **Step 1:** `TAKEAWAYS.md` → "Quantifiable changes": add the baseline accuracy, structured accuracy, `first_attempt_valid_rate`, `final_valid_rate`, `retry_rate`, `fallback_rate`, `source_hit_rate`, the spike table (clean / needs-extraction / unparseable per `think` setting), and the latency delta. Fill the Phase 1 resume bullet's `X%` in `ROADMAP.md` with `first_attempt_valid_rate` (and say "after one retry: Y%").
- [ ] **Step 2:** Tick Phase 1 boxes in `ROADMAP.md`. Update `STATUS.md` (new feature line under "Shipped features", flag documented as **off in production until Ken enables it**, real test count, marker).
- [ ] **Step 3:** Whole-branch review (`/code-review`), fix findings, run `.venv/bin/python -m pytest -q`, `ruff check .`, `python scripts/check_pinned_deps.py`.
- [ ] **Step 4:** Merge to `main` locally (saved preference), commit the docs refresh. **Do not push or deploy** without Ken's go-ahead.
- [ ] **Step 5 (Ken, deploy + enable — two separate decisions):**
  1. Deploy the code with the flag still off (same commands as Task 0.4 Step 5). `pip install` will pick up the `pydantic` pin. The first request after restart migrates `data/observability.db` automatically (adds 3 nullable columns, non-destructive).
  2. Enable: add `STRUCTURED_ASK=1` to `/opt/pikarag/.env`, `sudo systemctl restart pikarag-bot.service`, try 3–4 `/ask` calls, check `/debug-last` shows the structured line and the reply shows `Sources: … — …` tags.
  3. Rollback: remove the line and restart. No code revert needed.

**Phase 1 done when:** the rates above are measured on all 48 golden questions and recorded in `TAKEAWAYS.md`; the deterministic validation tests (`test_rag_schema.py`, `test_rag_structured.py`, the structured cases in `test_bot_ask.py`) run in CI; every pre-existing test passes unmodified; Ken has deployed (flag off) and decided on enabling.

---

## Self-review (checked against `ROADMAP.md`)

**Coverage:**
- Phase 0: diagnose the auth error (0.1 + guard 0.2), prepare mention-Q&A deploy (0.4), confirm green (0.3), STATUS accuracy (0.5). ✔
- Phase 1 roadmap bullets → tasks: Pydantic model (1.2) · chunk IDs visible (1.5) · Ollama `format` (1.4) · two-layer validation (1.3) · retry once → "I don't know" + log failure type/retry count (1.3, 1.6, 1.7) · Discord citation tags (1.6) · five unit-test cases (1.3, plus 1.6) · `run_eval` rates over the 48 questions (1.9, 1.10) · thinking-model risk (1.1, extraction fallback in 1.3) · numbers into TAKEAWAYS (1.11). ✔

**Deliberate deviations from the roadmap (and why):** chunk IDs are reused, not newly created (finding 2); the example tag "usage, Pikalytics" is replaced by real chunk types (finding 3); a reserved `team-context` citation ID is added (finding 4); the DB migration and keyword-only log params are added (finding 5 and the `__defaults__` fixture trap in Task 1.7); a `source_hit_rate` grounding metric is added beyond plain validity.

**Type consistency:** `answer_structured(question, context_block, feedback=None) -> str` is the same signature in `OllamaAnswerer`, `CircuitBreaker`, and the test fakes; `StructuredResult.status` values are the `STATUS_*` constants used in `ask.py` and in `summarize_structured`; result-dict keys (`structured`, `citations`, `structured_status`, `retry_count`, `failure_kinds`) are identical across Tasks 1.6, 1.7, 1.8, 1.9.

**Open risks to watch while executing:** (1) Task 1.1's outcome can change `STRUCTURED_THINK`/`num_predict` and add latency; (2) `zip(retrieved_chunks, sources)` relies on both lists being built from the same `matches` — covered by a test in Task 1.6, keep it passing if `build_context_block` is ever refactored; (3) if the Oracle box's `observability.db` is large, the `ALTER TABLE` on first use is instant (SQLite adds nullable columns without rewriting rows).
