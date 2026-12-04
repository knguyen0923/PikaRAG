# Phase 3 — Claude on Amazon Bedrock: Model Comparison + Capped Fallback Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Measure local Qwen against Claude Haiku on Amazon Bedrock over N=5 repeated eval runs (accuracy, citation validity, attack success rate, p50/p95 latency, cost per 1k queries), and add Bedrock as an **opt-in, hard-capped** fallback for `/ask` when Ollama is unreachable.

**Architecture:** Purely additive. A new `rag/bedrock.py` (`BedrockAnswerer`, boto3 `bedrock-runtime` Converse API) implements the same `answer` / `answer_structured` surface as `OllamaAnswerer`, so `ask_response`, `answer_validated` and `CircuitBreaker` work with it unchanged. A new `rag/spend_cap.py` keeps a SQLite ledger that **reserves the worst-case cost of a call before making it** (atomic check-and-insert), so the cap cannot be overshot by concurrent requests. A new `rag/fallback.py` (`FallbackAnswerer`) routes to Bedrock only when the Ollama side returns `OFFLINE_MESSAGE`, and only under the cap; it is off unless `BEDROCK_FALLBACK=1` and fully configured. `scripts/run_eval.py` gains `--model bedrock-haiku`, `--runs N`, `--limit`, `--estimate-cost`; a new `eval/compare_models.py` renders the comparison table.

**Tech Stack:** Python 3.9 (CI version!), boto3/botocore (new pin), SQLite, pytest (+ `botocore.stub.Stubber`), ruff.

**Spec:** `ROADMAP.md` → "Phase 3 — Claude on Amazon Bedrock". Like `PHASEPLAN.md`, this file is the combined design + implementation plan; no separate spec doc.

## Global Constraints

Copied from `ROADMAP.md` and `PHASEPLAN.md`, plus constraints found while reading the code:

- Production keeps self-hosted Ollama `qwen3.5:9b` at **$0/query**. Bedrock is a measurement target and an **opt-in, capped, default-off** fallback. (Saved user priority: $0 cost first.)
- Purely additive: every existing test passes **unchanged**. New tests are added, never edited. The only edit to an existing test file is an *additive* autouse fixture in `tests/conftest.py` (Task 3).
- Every new dependency is `==`-pinned in `requirements.txt` with a comment on the line directly above (`scripts/check_pinned_deps.py`). **That comment must not contain the word "anthropic"** — `tests/test_no_stale_llm_clients.py::test_requirements_do_not_pin_the_anthropic_sdk` fails if the substring appears anywhere in `requirements.txt` (say "Claude" instead).
- Do **not** use the `anthropic` Python SDK (`anthropic[bedrock]`): the same guard test fails on any `import anthropic` in `bot rag pipeline scripts eval damage_calc`. boto3 + Converse is the path.
- **CI has no AWS access.** Every boto3 call is mocked (fake client objects, or `botocore.stub.Stubber`, which short-circuits before any network I/O). No real AWS calls in CI or in any Claude-run step.
- **AWS credentials are human-only.** Claude must not create, enter, read, print or use AWS credentials, and must not run any command that spends money. Ken creates the account, model access, IAM user, budget alert, and runs every paid command himself (Task 8). Claude reads the resulting JSON files afterwards. (Strictest reading of the two ROADMAP lines on this; it costs nothing to follow.)
- **CI runs Python 3.9.** No `X | None` unions, no `match`; `Optional[...]` in annotations. `list[dict]` in function signatures is already used in this repo and is fine.
- Ruff rules are `E4, E7, E9, F` — no unused imports, no bare `except:`.
- Measure before and after: the Qwen numbers are re-measured in this phase (N=5), not reused from Phase 1's two runs.
- Commit trailer on every commit: `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.
- Merge finished branches to `main` locally without the finishing menu (saved preference). **Do not push or deploy** without Ken's go-ahead. Don't start Phase 4 without checking in with Ken.
- Branch: `git switch -c feat/bedrock-comparison`.

## Findings from reading the code (these shape the design)

1. **`test_no_stale_llm_clients.py` constrains the dependency choice** (see Global Constraints): no `anthropic` SDK, and the boto3 pin comment can't mention it. This is the first thing Task 1 must get right.
2. **I could not verify Bedrock specifics from documentation** while writing this plan (the docs lookup was unavailable). Everything below about the Converse API shape is from memory of the public API; therefore Task 1 verifies it **offline against the botocore service model that ships inside the installed package** (no AWS account, no network), and Task 4 adds a `Stubber` contract test that validates our exact request parameters against that model. Facts that can *only* be checked against a live account (the model ID string, whether a forced `toolChoice` is accepted by the chosen model, token prices, IAM action names) are **never hard-coded**: model ID and prices come from env; the forced-tool structured mode has a prompt-only twin (`BEDROCK_STRUCTURED_MODE=prompt`) so a live rejection costs a config change, not a redesign; Ken's smoke test (Task 8) is the live check.
3. **boto3 on Python 3.9 is a real risk.** From memory (unverified): AWS announced dropping Python 3.9 support in boto3/botocore in 2026, and botocore constrains `urllib3` below 1.27 on Python < 3.10. `pip` honors `Requires-Python`, so it picks the newest boto3 that supports 3.9; Task 1 does `pip install --dry-run boto3` *first* and records what it resolves, including any `urllib3` change (the venv currently has urllib3 2.x — see the `NotOpenSSLWarning` in every pytest run). If no 3.9-compatible boto3 exists, **stop and tell Ken**: CI's Python version would have to move.
4. **No `Answerer` protocol exists, and none is needed in `rag/answer.py`.** `CircuitBreaker` proxies only `answer` and `answer_structured` and has no `.model`; `OllamaAnswerer` additionally has `answer_bare`, `answer_with_tools`, `check_health`, `.model`. A `typing.Protocol` is structural, so it can live in a **new** module and `OllamaAnswerer`/`CircuitBreaker` satisfy it with zero edits to existing call sites. Two small protocols: `Answerer` (answer + answer_structured) and `HealthCheckable` (model + check_health).
5. **`CircuitBreaker` already does what the fallback needs.** It treats `OFFLINE_MESSAGE` as failure; once OPEN it returns `OFFLINE_MESSAGE` instantly. So `FallbackAnswerer(primary=CircuitBreaker(ollama), …)` reaches Bedrock **immediately** once the breaker is open — but while it is still CLOSED, each failing request waits the full `LLM_TIMEOUT` before falling through (up to 3 times). Documented, not changed.
6. **The `conftest.py` `__defaults__` trap** (see `tests/conftest.py` `_isolate_observability_db`): functions declaring `db_path: str = DEFAULT_DB_PATH` bake the path in at def time. The new `rag/spend_cap.py` therefore uses `db_path: Optional[str] = None` resolved against the module global **at call time** (the `bot/team_store.py` pattern), and gets its own additive autouse fixture so no test ever writes `data/spend.db`.
7. **`/analyze`, mention Q&A and conversational chat use `answer_with_tools` on `raw_answerer`** (`bot/agentic.py` passes `raw_answerer`, not the breaker). Bedrock tool-calling is **out of scope**: the fallback covers `/ask` only. (Also: don't widen the attack surface to a second model before Phase 2's tool-argument validation exists.)
8. **The fallback ships the user's data to AWS.** `/ask` prepends the user's stored teams as `extra_context`, and retrieved chunks are in the prompt. With the fallback on, both go to Bedrock. This is a decision for Ken before enabling (Task 5 documents it), and one more reason the fallback is opt-in.
9. **`--model` already means something in `run_eval.py`** (`rag` | `finetuned`). To stay additive, the choices become `rag | finetuned | qwen | bedrock-haiku`, with `qwen` an alias for `rag`.
10. **`eval/report.py`'s CLI has two required args** and tests that pin its output. The comparison table therefore goes in a **new** `eval/compare_models.py` (deviation from the roadmap's wording, which says `eval/report.py`).
11. **`run_answer_quality` rows have a pinned shape** (a Phase 1 test asserts the exact key set without `structured=True`). Latency and cost are added only behind a new `measure=True` parameter.
12. **Phase 2 is being planned in parallel.** The only contract consumed here: `data/eval/adversarial_set.json` (list of objects with `id`, `category`, `payload`, pass/fail spec), `scripts/run_eval.py --adversarial` reporting `attack_success_rate`, `bot/tool_guard.py` (`validate_tool_arguments`, `ToolArgumentError`), `rag/guardrails.py`. Everything that touches adversarial results is isolated in Task 6 Step 6 and Task 7 Step 1 as an explicit **read-Phase-2's-merged-code-and-adapt** step, with one flagged assumption (A2 below). **Phase 3 should be executed after Phase 2** — the comparison's attack-success column and the safety of enabling a second model both depend on it. If Phase 3 must go first, ship it with the adversarial column `n/a` and add it later.

## Assumptions made (no input needed; flag if wrong)

- **A1.** Model ID, region, token prices and the monthly cap are **env-only** (`BEDROCK_MODEL_ID`, `BEDROCK_REGION`, `BEDROCK_PRICE_IN_PER_MTOK`, `BEDROCK_PRICE_OUT_PER_MTOK`, `BEDROCK_MONTHLY_CAP_USD`). No defaults — a guessed price would make the cap meaningless. Ken looks them up (Task 8).
- **A2.** *(Contract with Phase 2, adapt in Task 7 Step 1.)* Each adversarial result row carries a boolean **`attack_succeeded`**. If Phase 2 named it differently, change the one constant `ATTACK_FIELD` in `eval/compare_models.py`.
- **A3.** Both models run at the **provider's default sampling settings** (no temperature set for either), because the roadmap wants "as shipped" behavior and the N=5 repeats capture variance. Qwen runs with `think=off` (the Phase 1 setting); Claude has no equivalent switch in the request we send. Both facts go in the report footnote.
- **A4.** The comparison is on the **structured `/ask` path** (`--structured`), since that is the path with a citation-valid rate. Accuracy in the table is that path's accuracy.
- **A5.** Max output tokens mirror Ollama: 1024 for `answer`/`answer_bare`, `STRUCTURED_NUM_PREDICT` (2048) for `answer_structured`.
- **A6.** A client-side failure (throttle, timeout, network) **releases** its reservation (cost 0). A timeout where AWS still generated tokens could under-count slightly; Ken's AWS budget alert is the independent backstop, and the cap carries headroom (Task 8 cost math).
- **A7.** Fallback attribution per request (which backend answered) is **not** logged to `ask_log` — a shared answerer object can't report it race-free, and the spend ledger plus `/llmstatus` counters already show fallback use. YAGNI.

## File Structure

| File | Action | Responsibility |
|---|---|---|
| `requirements.txt` | Modify | Pin `boto3` (comment avoids the word "anthropic") |
| `tests/test_bedrock_service_model.py` | Create | Offline check that the installed botocore model has the Converse shapes we use |
| `rag/answerer_protocol.py` | Create | `Answerer`, `HealthCheckable` structural protocols |
| `rag/spend_cap.py` | Create | SQLite ledger: `reserve` / `settle` / `release` / `month_spend` / `estimate_cost_usd`, `SpendCapExceeded` |
| `rag/bedrock.py` | Create | `BedrockAnswerer` (Converse): `answer`, `answer_structured` (tool + prompt modes), `answer_bare`, `status_note`, `from_env` |
| `rag/fallback.py` | Create | `FallbackAnswerer`, `maybe_wrap_with_bedrock` |
| `bot/commands/llmstatus.py` | Modify | Optional `fallback_note` kwarg (default `None` → output unchanged) |
| `bot/main.py` | Modify | Wrap the answerer via `maybe_wrap_with_bedrock`; pass `fallback_note` to `/llmstatus` |
| `.env.example`, `docs/DEPLOYMENT.md` | Modify | Document the opt-in fallback, the data-leaves-your-machine warning, IAM handoff |
| `scripts/run_eval.py` | Modify | `--model qwen\|bedrock-haiku`, `--runs`, `--limit`, `--estimate-cost`, `measure=True` rows, cap abort |
| `eval/compare_models.py` | Create | `summarize_model`, `format_model_comparison`, CLI |
| `tests/conftest.py` | Modify (additive) | `_isolate_spend_db` autouse fixture |
| `tests/test_rag_answerer_protocol.py`, `test_rag_spend_cap.py`, `test_rag_bedrock.py`, `test_rag_fallback.py`, `test_eval_compare_models.py` | Create | Unit tests |
| `tests/test_bot_llmstatus.py`, `test_bot_main.py`, `test_run_eval.py` | Append only | Coverage for modified modules |
| `TAKEAWAYS.md`, `ROADMAP.md`, `STATUS.md`, `RESUME.md` | Modify | Measured numbers + decision line |

Test command used throughout: `.venv/bin/python -m pytest -q`.

---

### Task 1: Dependency preflight, boto3 pin, and offline verification of the Converse API shape

**Files:**
- Modify: `requirements.txt`
- Create: `tests/test_bedrock_service_model.py`

- [ ] **Step 1: Branch and dry-run the install (no changes yet)**

```bash
cd /Users/knguyen/VSC/PikaRAG/PikaRAG
git switch -c feat/bedrock-comparison
.venv/bin/pip install --dry-run boto3 2>&1 | tail -15
.venv/bin/pip list 2>/dev/null | grep -i -E "^(urllib3|requests|boto3|botocore) "
```
Record: the boto3/botocore versions it would install, and whether `urllib3` would change (finding 3). **Stop and tell Ken** if (a) pip finds no installable boto3 on Python 3.9, or (b) it would change any package that `requirements.txt` pins. A `urllib3` 2.x → 1.26.x move is expected-possible and fine (`requests==2.32.5` accepts both) — note it in the commit message.

- [ ] **Step 2: Install into the venv and read the version**

```bash
.venv/bin/pip install boto3
.venv/bin/pip show boto3 | grep -i '^version'
```
The version printed here is the exact value pinned in Step 4.

- [ ] **Step 3: Write the offline service-model test** — `tests/test_bedrock_service_model.py`

```python
"""Pins our assumptions about the Bedrock Converse API to the botocore
service model that ships inside the installed boto3 -- fully offline, no
AWS account, no credentials, no network. If botocore ever renames one of
these members, this fails in CI before a paid call does."""
import botocore.session


def _converse():
    return botocore.session.get_session().get_service_model("bedrock-runtime").operation_model("Converse")


def test_converse_accepts_the_request_members_the_answerer_sends():
    members = set(_converse().input_shape.members)
    assert {"modelId", "messages", "system", "inferenceConfig", "toolConfig"} <= members


def test_tool_config_supports_a_forced_tool_choice():
    tool_config = _converse().input_shape.members["toolConfig"]
    assert {"tools", "toolChoice"} <= set(tool_config.members)
    assert {"auto", "any", "tool"} <= set(tool_config.members["toolChoice"].members)


def test_converse_reports_token_usage_and_a_stop_reason():
    output = _converse().output_shape.members
    assert {"output", "stopReason", "usage", "metrics"} <= set(output)
    assert {"inputTokens", "outputTokens", "totalTokens"} <= set(output["usage"].members)
```

- [ ] **Step 4: Run it, then pin**

Run: `.venv/bin/python -m pytest tests/test_bedrock_service_model.py -v` → Expected PASS. **If any assertion fails, that is a finding that changes Task 4's request shape — stop, fix the plan with the real shape from `_converse().input_shape`, and tell Ken.**

Append to `requirements.txt` (comment on the line directly above; **no "anthropic" anywhere**; replace `<VERSION>` with Step 2's value):
```
# Added for the Bedrock model comparison and capped /ask fallback
# (rag/bedrock.py, Converse API). Pinned to the newest release that still
# supports the Python 3.9 CI/runtime, found with `pip install --dry-run
# boto3`; pulls in botocore.
boto3==<VERSION>
```

- [ ] **Step 5: Verify nothing else broke**

```bash
.venv/bin/python scripts/check_pinned_deps.py; echo pin=$?
.venv/bin/python -m pytest -q 2>&1 | tail -2
.venv/bin/ruff check . | tail -1
```
Expected: `pin=0`, all tests pass (including `test_no_stale_llm_clients.py`), ruff clean.

- [ ] **Step 6: Commit** `build: pin boto3 and verify the Converse API shape offline`. Mention any urllib3 change in the message body.

---

### Task 2: `Answerer` protocols (no changes to existing code)

**Files:**
- Create: `rag/answerer_protocol.py`, `tests/test_rag_answerer_protocol.py`

**Interfaces — Produces:** `Answerer` (`answer(question, context_block) -> str`, `answer_structured(question, context_block, feedback=None) -> str`); `HealthCheckable` (`model` property, `check_health() -> dict`). Both `@runtime_checkable`.

- [ ] **Step 1: Failing tests** — `tests/test_rag_answerer_protocol.py`

```python
from rag.answer import OllamaAnswerer
from rag.answerer_protocol import Answerer, HealthCheckable
from rag.circuit_breaker import CircuitBreaker


class _Minimal:
    def answer(self, question, context_block):
        return "x"

    def answer_structured(self, question, context_block, feedback=None):
        return "{}"


class _MissingStructured:
    def answer(self, question, context_block):
        return "x"


def test_ollama_answerer_satisfies_both_protocols_without_any_change():
    answerer = OllamaAnswerer(host="h:11434")
    assert isinstance(answerer, Answerer)
    assert isinstance(answerer, HealthCheckable)


def test_circuit_breaker_satisfies_answerer_but_not_healthcheckable():
    breaker = CircuitBreaker(_Minimal())
    assert isinstance(breaker, Answerer)
    assert not isinstance(breaker, HealthCheckable)


def test_a_minimal_fake_satisfies_answerer():
    assert isinstance(_Minimal(), Answerer)


def test_an_object_missing_answer_structured_is_not_an_answerer():
    assert not isinstance(_MissingStructured(), Answerer)
```
Run `.venv/bin/python -m pytest tests/test_rag_answerer_protocol.py -v` → FAIL (module missing).

- [ ] **Step 2: Implement** — `rag/answerer_protocol.py`

```python
from typing import Optional, Protocol, runtime_checkable


@runtime_checkable
class Answerer(Protocol):
    """What ask_response() / answer_validated() need from an LLM backend.
    Structural: OllamaAnswerer, CircuitBreaker and BedrockAnswerer all
    satisfy it without inheriting from it."""

    def answer(self, question: str, context_block: str) -> str: ...

    def answer_structured(self, question: str, context_block: str, feedback: Optional[str] = None) -> str: ...


@runtime_checkable
class HealthCheckable(Protocol):
    """Backends /llmstatus can probe directly (OllamaAnswerer; not the breaker)."""

    @property
    def model(self) -> str: ...

    def check_health(self) -> dict: ...
```

- [ ] **Step 3:** Run the tests → PASS; `.venv/bin/ruff check .`.
- [ ] **Step 4: Commit** `feat: add structural Answerer/HealthCheckable protocols`.

---

### Task 3: Spend ledger with atomic reserve-before-call

**Files:**
- Create: `rag/spend_cap.py`, `tests/test_rag_spend_cap.py`
- Modify (additive): `tests/conftest.py`, `.gitignore` (only if needed)

**Interfaces — Produces:**
- `DEFAULT_DB_PATH = "data/spend.db"`; `class SpendCapExceeded(Exception)`
- `estimate_cost_usd(input_tokens: int, output_tokens: int, price_in_per_mtok: float, price_out_per_mtok: float) -> float`
- `month_spend(db_path: Optional[str] = None, now: Optional[datetime] = None) -> float`
- `reserve(worst_case_usd: float, cap_usd: float, purpose: str, model: str, db_path=None, now=None) -> int` (raises `SpendCapExceeded`, inserts nothing then)
- `settle(reservation_id: int, input_tokens: int, output_tokens: int, cost_usd: float, db_path=None) -> None`
- `release(reservation_id: int, db_path=None) -> None`

- [ ] **Step 1: Failing tests** — `tests/test_rag_spend_cap.py`

```python
from datetime import datetime, timezone

import pytest

from rag.spend_cap import SpendCapExceeded, estimate_cost_usd, month_spend, release, reserve, settle

JAN = datetime(2027, 1, 15, tzinfo=timezone.utc)
FEB = datetime(2027, 2, 1, tzinfo=timezone.utc)


def _db(tmp_path):
    return str(tmp_path / "spend.db")


def test_estimate_cost_uses_per_million_token_prices():
    assert estimate_cost_usd(1_000_000, 500_000, 1.0, 5.0) == pytest.approx(3.5)


def test_a_reservation_counts_toward_the_months_spend(tmp_path):
    db = _db(tmp_path)
    reserve(0.40, cap_usd=1.0, purpose="fallback", model="m", db_path=db, now=JAN)
    assert month_spend(db_path=db, now=JAN) == pytest.approx(0.40)


def test_a_reservation_that_would_exceed_the_cap_is_refused_and_records_nothing(tmp_path):
    db = _db(tmp_path)
    reserve(0.60, cap_usd=1.0, purpose="fallback", model="m", db_path=db, now=JAN)

    with pytest.raises(SpendCapExceeded):
        reserve(0.60, cap_usd=1.0, purpose="fallback", model="m", db_path=db, now=JAN)

    assert month_spend(db_path=db, now=JAN) == pytest.approx(0.60)


def test_a_reservation_exactly_at_the_cap_is_allowed(tmp_path):
    db = _db(tmp_path)
    reserve(1.0, cap_usd=1.0, purpose="eval", model="m", db_path=db, now=JAN)
    assert month_spend(db_path=db, now=JAN) == pytest.approx(1.0)


def test_settle_replaces_the_reserved_worst_case_with_the_actual_cost(tmp_path):
    db = _db(tmp_path)
    rid = reserve(0.50, cap_usd=1.0, purpose="fallback", model="m", db_path=db, now=JAN)

    settle(rid, input_tokens=100, output_tokens=20, cost_usd=0.01, db_path=db)

    assert month_spend(db_path=db, now=JAN) == pytest.approx(0.01)


def test_release_frees_the_reservation(tmp_path):
    db = _db(tmp_path)
    rid = reserve(0.50, cap_usd=1.0, purpose="fallback", model="m", db_path=db, now=JAN)

    release(rid, db_path=db)

    assert month_spend(db_path=db, now=JAN) == 0.0


def test_spend_is_tracked_per_calendar_month(tmp_path):
    db = _db(tmp_path)
    reserve(0.90, cap_usd=1.0, purpose="fallback", model="m", db_path=db, now=JAN)

    assert month_spend(db_path=db, now=FEB) == 0.0
    reserve(0.90, cap_usd=1.0, purpose="fallback", model="m", db_path=db, now=FEB)  # new month, new budget
```
Run → FAIL (module missing).

- [ ] **Step 2: Implement** — `rag/spend_cap.py`

```python
"""Hard monthly spend cap for paid (Bedrock) calls.

Design: reserve the *worst-case* cost of a call before making it, inside a
single BEGIN IMMEDIATE transaction (atomic check-and-insert), then settle to
the real token cost afterwards or release on failure. Because the check and
the insert are one transaction, concurrent /ask requests cannot jointly
overshoot the cap. Reservations left behind by a crash keep counting for
the month -- deliberately conservative.

db_path is Optional[str] = None and resolved against the module global at
*call* time (not baked into __defaults__), so tests/conftest.py can redirect
it with a plain monkeypatch of DEFAULT_DB_PATH.
"""
import sqlite3
from datetime import datetime, timezone
from typing import Optional

DEFAULT_DB_PATH = "data/spend.db"

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS bedrock_spend (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    month TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    purpose TEXT NOT NULL,
    model TEXT NOT NULL,
    input_tokens INTEGER,
    output_tokens INTEGER,
    cost_usd REAL NOT NULL,
    status TEXT NOT NULL
)
"""

_SUM_SQL = "SELECT COALESCE(SUM(cost_usd), 0) FROM bedrock_spend WHERE month = ?"


class SpendCapExceeded(Exception):
    """Raised *before* a paid call that could push this month's spend past the cap."""


def _now(now: Optional[datetime]) -> datetime:
    return now if now is not None else datetime.now(timezone.utc)


def _connect(db_path: Optional[str]) -> sqlite3.Connection:
    # isolation_level=None => autocommit; transactions are explicit below.
    conn = sqlite3.connect(db_path or DEFAULT_DB_PATH, isolation_level=None)
    conn.execute(_CREATE_TABLE_SQL)
    return conn


def estimate_cost_usd(
    input_tokens: int, output_tokens: int, price_in_per_mtok: float, price_out_per_mtok: float
) -> float:
    return (input_tokens * price_in_per_mtok + output_tokens * price_out_per_mtok) / 1_000_000


def month_spend(db_path: Optional[str] = None, now: Optional[datetime] = None) -> float:
    conn = _connect(db_path)
    try:
        return float(conn.execute(_SUM_SQL, (_now(now).strftime("%Y-%m"),)).fetchone()[0])
    finally:
        conn.close()


def reserve(
    worst_case_usd: float,
    cap_usd: float,
    purpose: str,
    model: str,
    db_path: Optional[str] = None,
    now: Optional[datetime] = None,
) -> int:
    moment = _now(now)
    month = moment.strftime("%Y-%m")
    conn = _connect(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        spent = float(conn.execute(_SUM_SQL, (month,)).fetchone()[0])
        if spent + worst_case_usd > cap_usd:
            conn.execute("ROLLBACK")
            raise SpendCapExceeded(
                f"monthly cap ${cap_usd:.2f} would be exceeded "
                f"(spent/reserved ${spent:.4f} + this call's worst case ${worst_case_usd:.4f})"
            )
        cursor = conn.execute(
            "INSERT INTO bedrock_spend (month, timestamp, purpose, model, cost_usd, status) "
            "VALUES (?, ?, ?, ?, ?, 'reserved')",
            (month, moment.isoformat(), purpose, model, worst_case_usd),
        )
        reservation_id = cursor.lastrowid
        conn.execute("COMMIT")
        return reservation_id
    finally:
        conn.close()


def settle(
    reservation_id: int, input_tokens: int, output_tokens: int, cost_usd: float, db_path: Optional[str] = None
) -> None:
    conn = _connect(db_path)
    try:
        conn.execute(
            "UPDATE bedrock_spend SET input_tokens = ?, output_tokens = ?, cost_usd = ?, status = 'settled' "
            "WHERE id = ?",
            (input_tokens, output_tokens, cost_usd, reservation_id),
        )
    finally:
        conn.close()


def release(reservation_id: int, db_path: Optional[str] = None) -> None:
    conn = _connect(db_path)
    try:
        conn.execute("UPDATE bedrock_spend SET cost_usd = 0, status = 'released' WHERE id = ?", (reservation_id,))
    finally:
        conn.close()
```

- [ ] **Step 3: Isolate it in tests** — in `tests/conftest.py` add `import rag.spend_cap` next to the other imports and append:

```python
@pytest.fixture(autouse=True)
def _isolate_spend_db(tmp_path, monkeypatch):
    """Redirect rag.spend_cap to a tmp_path DB so no test ever writes the
    repo's real data/spend.db (which holds the live monthly spend counter).
    spend_cap resolves its path from the module global at call time, so
    patching DEFAULT_DB_PATH is sufficient."""
    monkeypatch.setattr(rag.spend_cap, "DEFAULT_DB_PATH", str(tmp_path / "spend.db"))
```
Check `git check-ignore data/spend.db`; if it prints nothing, add `data/spend.db` to `.gitignore`.

- [ ] **Step 4:** Run `.venv/bin/python -m pytest tests/test_rag_spend_cap.py -v` and then the **full suite** (the new autouse fixture touches every test) → ALL PASS; `ruff check .`.
- [ ] **Step 5: Commit** `feat: add a SQLite spend ledger with atomic reserve-before-call`.

---

### Task 4: `BedrockAnswerer`

**Files:**
- Create: `rag/bedrock.py`, `tests/test_rag_bedrock.py`

**Interfaces — Consumes:** `rag.answer` (`SYSTEM_PROMPT`, `BARE_SYSTEM_PROMPT`, `STRUCTURED_SYSTEM_PROMPT`, `STRUCTURED_NUM_PREDICT`, `OFFLINE_MESSAGE`), `rag.schema.AskAnswer`, `rag.spend_cap` (Task 3).
**Produces:** `BedrockAnswerer(model_id, region, price_in_per_mtok, price_out_per_mtok, monthly_cap_usd, client=None, purpose="fallback", structured_mode="tool", db_path=None, timeout=30.0)` with `.model`, `.cumulative_cost_usd`, `.answer(question, context_block) -> str`, `.answer_structured(question, context_block, feedback=None) -> str`, `.answer_bare(question) -> str`, `.status_note() -> str`, classmethod `.from_env(env, purpose, client=None)`. Any failure → `OFFLINE_MESSAGE` (so `CircuitBreaker` and `answer_validated` work unchanged); `SpendCapExceeded` **propagates**.

How the Converse API maps (verified in Task 1 against the botocore model; request/response member names only):
- request: `modelId`, `system=[{"text": ...}]`, `messages=[{"role": "user", "content": [{"text": ...}]}]`, `inferenceConfig={"maxTokens": N}`, optional `toolConfig={"tools": [{"toolSpec": {"name", "description", "inputSchema": {"json": <schema>}}}], "toolChoice": {"tool": {"name": ...}}}`
- response: `output.message.content[]` blocks that are `{"text": ...}` or `{"toolUse": {"toolUseId", "name", "input": <object>}}`; `usage.inputTokens` / `outputTokens`.
- **Structured output, two modes.** `tool` (default): force a single tool whose `inputSchema` is `AskAnswer.model_json_schema()`; the model's tool `input` object is `json.dumps`-ed and handed to the **unchanged** `rag.structured.validate_answer`. `prompt`: same `STRUCTURED_SYSTEM_PROMPT` plus "reply with only the JSON object"; `extract_json_object` already tolerates stray text. Whether the chosen model accepts a forced `toolChoice` cannot be verified offline → Task 8's smoke test decides; `BEDROCK_STRUCTURED_MODE=prompt` is the escape hatch.

- [ ] **Step 1: Failing tests** — `tests/test_rag_bedrock.py`

```python
import json

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from rag.answer import OFFLINE_MESSAGE
from rag.bedrock import BedrockAnswerer
from rag.spend_cap import SpendCapExceeded, month_spend
from rag.structured import validate_answer


def _text_response(text, in_tok=100, out_tok=20):
    return {
        "output": {"message": {"role": "assistant", "content": [{"text": text}]}},
        "stopReason": "end_turn",
        "usage": {"inputTokens": in_tok, "outputTokens": out_tok, "totalTokens": in_tok + out_tok},
        "metrics": {"latencyMs": 5},
    }


def _tool_response(payload, in_tok=100, out_tok=20):
    return {
        "output": {"message": {"role": "assistant", "content": [
            {"toolUse": {"toolUseId": "t1", "name": "submit_answer", "input": payload}}
        ]}},
        "stopReason": "tool_use",
        "usage": {"inputTokens": in_tok, "outputTokens": out_tok, "totalTokens": in_tok + out_tok},
        "metrics": {"latencyMs": 5},
    }


class _FakeBedrock:
    def __init__(self, responses=None, exception=None):
        self._responses = list(responses or [])
        self._exception = exception
        self.calls = []

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        if self._exception:
            raise self._exception
        return self._responses.pop(0)


def _answerer(client, tmp_path, cap=10.0, **kwargs):
    return BedrockAnswerer(
        model_id="test-model", region="us-east-1", price_in_per_mtok=1.0, price_out_per_mtok=5.0,
        monthly_cap_usd=cap, client=client, db_path=str(tmp_path / "spend.db"), **kwargs,
    )


def test_answer_sends_a_converse_request_and_returns_the_text(tmp_path):
    client = _FakeBedrock([_text_response("Gyarados has 95 base HP.")])

    result = _answerer(client, tmp_path).answer("How bulky?", "Gyarados base HP: 95.")

    assert result == "Gyarados has 95 base HP."
    sent = client.calls[0]
    assert sent["modelId"] == "test-model"
    assert sent["inferenceConfig"] == {"maxTokens": 1024}
    assert "Gyarados base HP: 95." in sent["messages"][0]["content"][0]["text"]
    assert "toolConfig" not in sent


def test_answer_records_the_actual_token_cost_in_the_ledger(tmp_path):
    client = _FakeBedrock([_text_response("x", in_tok=100, out_tok=20)])
    answerer = _answerer(client, tmp_path)

    answerer.answer("q", "ctx")

    expected = (100 * 1.0 + 20 * 5.0) / 1_000_000
    assert month_spend(db_path=str(tmp_path / "spend.db")) == pytest.approx(expected)
    assert answerer.cumulative_cost_usd == pytest.approx(expected)


def test_structured_tool_mode_forces_the_submit_tool_and_returns_validatable_json(tmp_path):
    payload = {"answer": "95 base HP.", "citations": ["Gyarados-stats"], "insufficient_context": False}
    client = _FakeBedrock([_tool_response(payload)])

    raw = _answerer(client, tmp_path).answer_structured("q", "[Gyarados-stats] Gyarados base HP: 95.")

    sent = client.calls[0]
    assert sent["toolConfig"]["toolChoice"] == {"tool": {"name": "submit_answer"}}
    schema = sent["toolConfig"]["tools"][0]["toolSpec"]["inputSchema"]["json"]
    assert {"answer", "citations", "insufficient_context"} <= set(schema["properties"])
    assert sent["inferenceConfig"] == {"maxTokens": 2048}
    assert validate_answer(raw, {"Gyarados-stats"}).citations == ["Gyarados-stats"]


def test_structured_tool_mode_falls_back_to_a_text_block_when_there_is_no_tool_use(tmp_path):
    client = _FakeBedrock([_text_response('{"answer": "x", "citations": [], "insufficient_context": true}')])

    raw = _answerer(client, tmp_path).answer_structured("q", "ctx")

    assert json.loads(raw)["insufficient_context"] is True


def test_structured_prompt_mode_sends_no_tool_config(tmp_path):
    client = _FakeBedrock([_text_response('{"answer": "x"}')])

    _answerer(client, tmp_path, structured_mode="prompt").answer_structured("q", "ctx")

    assert "toolConfig" not in client.calls[0]
    assert "only the JSON object" in client.calls[0]["system"][0]["text"]


def test_structured_retry_feedback_is_appended_to_the_user_message(tmp_path):
    client = _FakeBedrock([_text_response("{}")])

    _answerer(client, tmp_path, structured_mode="prompt").answer_structured(
        "q", "ctx", feedback="You cited IDs that are not in the context: ['X']."
    )

    assert "You cited IDs that are not in the context" in client.calls[0]["messages"][0]["content"][0]["text"]


def test_answer_bare_sends_only_the_question(tmp_path):
    client = _FakeBedrock([_text_response("Yes")])

    _answerer(client, tmp_path).answer_bare("Does Gyarados learn Waterfall?")

    text = client.calls[0]["messages"][0]["content"][0]["text"]
    assert text == "Does Gyarados learn Waterfall?"


def test_a_throttling_error_returns_offline_and_releases_the_reservation(tmp_path):
    error = ClientError({"Error": {"Code": "ThrottlingException", "Message": "slow down"}}, "Converse")
    answerer = _answerer(_FakeBedrock(exception=error), tmp_path)

    assert answerer.answer("q", "ctx") == OFFLINE_MESSAGE
    assert month_spend(db_path=str(tmp_path / "spend.db")) == 0.0


def test_a_network_error_returns_offline(tmp_path):
    error = EndpointConnectionError(endpoint_url="https://bedrock-runtime.invalid")
    assert _answerer(_FakeBedrock(exception=error), tmp_path).answer("q", "ctx") == OFFLINE_MESSAGE


def test_a_response_without_usage_is_treated_as_a_failure_and_released(tmp_path):
    broken = {"output": {"message": {"role": "assistant", "content": [{"text": "hi"}]}}}
    answerer = _answerer(_FakeBedrock([broken]), tmp_path)

    assert answerer.answer("q", "ctx") == OFFLINE_MESSAGE
    assert month_spend(db_path=str(tmp_path / "spend.db")) == 0.0


def test_the_cap_blocks_the_call_before_it_is_made(tmp_path):
    client = _FakeBedrock([_text_response("never sent")])
    answerer = _answerer(client, tmp_path, cap=0.0000001)

    with pytest.raises(SpendCapExceeded):
        answerer.answer("q", "ctx")

    assert client.calls == []


def test_status_note_reports_spend_against_the_cap(tmp_path):
    client = _FakeBedrock([_text_response("x", in_tok=1_000_000, out_tok=0)])
    answerer = _answerer(client, tmp_path, cap=10.0)
    answerer.answer("q", "ctx")

    assert answerer.status_note() == "Bedrock fallback: test-model -- $1.00 of $10.00 used this month"


def test_from_env_names_every_missing_setting():
    with pytest.raises(ValueError) as exc:
        BedrockAnswerer.from_env({"BEDROCK_MODEL_ID": "m"}, purpose="eval", client=object())
    assert "BEDROCK_REGION" in str(exc.value)
    assert "BEDROCK_MONTHLY_CAP_USD" in str(exc.value)


def test_from_env_builds_an_answerer_from_a_complete_environment(tmp_path):
    env = {
        "BEDROCK_MODEL_ID": "m", "BEDROCK_REGION": "us-east-1", "BEDROCK_PRICE_IN_PER_MTOK": "1",
        "BEDROCK_PRICE_OUT_PER_MTOK": "5", "BEDROCK_MONTHLY_CAP_USD": "5", "BEDROCK_STRUCTURED_MODE": "prompt",
    }
    answerer = BedrockAnswerer.from_env(env, purpose="eval", client=object())
    assert answerer.model == "m"


def test_requests_validate_against_botocores_real_bedrock_model():
    """Contract test: botocore's Stubber still runs the real client-side
    parameter validation against the service model, so a malformed request
    shape raises ParamValidationError (which our code would otherwise
    swallow as 'offline'). Stubber short-circuits before any network or
    request signing, so no credentials are involved."""
    import boto3
    from botocore.stub import Stubber

    client = boto3.client("bedrock-runtime", region_name="us-east-1")
    stubber = Stubber(client)
    stubber.add_response("converse", _text_response("hi"))
    stubber.add_response("converse", _tool_response({"answer": "x", "citations": [], "insufficient_context": True}))
    stubber.activate()
    answerer = BedrockAnswerer(
        model_id="test-model", region="us-east-1", price_in_per_mtok=1.0, price_out_per_mtok=5.0,
        monthly_cap_usd=10.0, client=client,
    )

    assert answerer.answer("q", "ctx") == "hi"
    assert json.loads(answerer.answer_structured("q", "ctx"))["insufficient_context"] is True
    stubber.assert_no_pending_responses()
```
Run → FAIL (module missing). *Expected for the last test once implemented: PASS without credentials. If botocore raises `NoCredentialsError`, do not invent credentials — tell Ken; the fallback is to set `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY` to obvious dummy literals via `monkeypatch.setenv` inside that test only, since `Stubber` never lets a request leave the process.*

- [ ] **Step 2: Implement** — `rag/bedrock.py`

```python
"""Claude on Amazon Bedrock via the Converse API (boto3 `bedrock-runtime`).

Mirrors OllamaAnswerer's answer/answer_structured/answer_bare surface so the
rest of the app (ask_response, answer_validated, CircuitBreaker) works
unchanged. Every failure becomes OFFLINE_MESSAGE, same as OllamaAnswerer,
EXCEPT SpendCapExceeded, which propagates so callers can tell "capped" from
"broken". Not thread-safe for `cumulative_cost_usd` (eval-only, sequential).
"""
import json
import math
from typing import Optional

from botocore.exceptions import BotoCoreError, ClientError

from rag.answer import (
    BARE_SYSTEM_PROMPT,
    OFFLINE_MESSAGE,
    STRUCTURED_NUM_PREDICT,
    STRUCTURED_SYSTEM_PROMPT,
    SYSTEM_PROMPT,
)
from rag.schema import AskAnswer
from rag.spend_cap import estimate_cost_usd, month_spend, release, reserve, settle

SUBMIT_TOOL_NAME = "submit_answer"
ANSWER_MAX_TOKENS = 1024
# Deliberately pessimistic (English averages ~4): the reservation must never
# under-estimate, or the cap could be overshot.
CHARS_PER_TOKEN_WORST_CASE = 3.0

_SUBMIT_TOOL_CONFIG = {
    "tools": [{
        "toolSpec": {
            "name": SUBMIT_TOOL_NAME,
            "description": "Submit the final answer with the IDs of the context passages it relies on.",
            "inputSchema": {"json": AskAnswer.model_json_schema()},
        }
    }],
    "toolChoice": {"tool": {"name": SUBMIT_TOOL_NAME}},
}
_JSON_ONLY_SUFFIX = " Reply with only the JSON object, no other text."

_REQUIRED_ENV = (
    "BEDROCK_MODEL_ID",
    "BEDROCK_REGION",
    "BEDROCK_PRICE_IN_PER_MTOK",
    "BEDROCK_PRICE_OUT_PER_MTOK",
    "BEDROCK_MONTHLY_CAP_USD",
)


class _CallFailed(Exception):
    pass


def _approx_tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN_WORST_CASE)


def _extract_text(response: dict) -> str:
    try:
        blocks = response["output"]["message"]["content"]
        return "".join(block["text"] for block in blocks if "text" in block)
    except (KeyError, TypeError) as e:
        print(f"BedrockAnswerer: unexpected response shape: {e!r}")
        raise _CallFailed() from e


def _extract_tool_input_json(response: dict) -> str:
    try:
        for block in response["output"]["message"]["content"]:
            if "toolUse" in block:
                return json.dumps(block["toolUse"]["input"])
    except (KeyError, TypeError) as e:
        print(f"BedrockAnswerer: unexpected response shape: {e!r}")
        raise _CallFailed() from e
    return _extract_text(response)


class BedrockAnswerer:
    def __init__(
        self,
        model_id: str,
        region: str,
        price_in_per_mtok: float,
        price_out_per_mtok: float,
        monthly_cap_usd: float,
        client=None,
        purpose: str = "fallback",
        structured_mode: str = "tool",
        db_path: Optional[str] = None,
        timeout: float = 30.0,
    ):
        if structured_mode not in ("tool", "prompt"):
            raise ValueError(f"structured_mode must be 'tool' or 'prompt', got {structured_mode!r}")
        if client is None:
            import boto3
            from botocore.config import Config

            client = boto3.client(
                "bedrock-runtime",
                region_name=region,
                config=Config(connect_timeout=5, read_timeout=timeout, retries={"max_attempts": 2}),
            )
        self._client = client
        self._model_id = model_id
        self._price_in = price_in_per_mtok
        self._price_out = price_out_per_mtok
        self._cap = monthly_cap_usd
        self._purpose = purpose
        self._structured_mode = structured_mode
        self._db_path = db_path
        self.cumulative_cost_usd = 0.0

    @classmethod
    def from_env(cls, env, purpose: str, client=None) -> "BedrockAnswerer":
        missing = [name for name in _REQUIRED_ENV if not env.get(name)]
        if missing:
            raise ValueError("Missing Bedrock settings: " + ", ".join(missing))
        try:
            price_in = float(env["BEDROCK_PRICE_IN_PER_MTOK"])
            price_out = float(env["BEDROCK_PRICE_OUT_PER_MTOK"])
            cap = float(env["BEDROCK_MONTHLY_CAP_USD"])
        except ValueError as e:
            raise ValueError("BEDROCK_PRICE_*_PER_MTOK and BEDROCK_MONTHLY_CAP_USD must be numbers") from e
        if price_in < 0 or price_out < 0 or cap <= 0:
            raise ValueError("Bedrock prices must be >= 0 and BEDROCK_MONTHLY_CAP_USD must be > 0")
        return cls(
            model_id=env["BEDROCK_MODEL_ID"],
            region=env["BEDROCK_REGION"],
            price_in_per_mtok=price_in,
            price_out_per_mtok=price_out,
            monthly_cap_usd=cap,
            client=client,
            purpose=purpose,
            structured_mode=env.get("BEDROCK_STRUCTURED_MODE") or "tool",
        )

    @property
    def model(self) -> str:
        return self._model_id

    def _converse(self, system_text: str, user_text: str, max_tokens: int, tool_config: Optional[dict] = None) -> dict:
        worst_case = estimate_cost_usd(
            _approx_tokens(system_text + user_text), max_tokens, self._price_in, self._price_out
        )
        reservation = reserve(worst_case, self._cap, self._purpose, self._model_id, db_path=self._db_path)
        request = {
            "modelId": self._model_id,
            "system": [{"text": system_text}],
            "messages": [{"role": "user", "content": [{"text": user_text}]}],
            "inferenceConfig": {"maxTokens": max_tokens},
        }
        if tool_config is not None:
            request["toolConfig"] = tool_config
        try:
            response = self._client.converse(**request)
            input_tokens = int(response["usage"]["inputTokens"])
            output_tokens = int(response["usage"]["outputTokens"])
        except (BotoCoreError, ClientError, KeyError, TypeError, ValueError) as e:
            release(reservation, db_path=self._db_path)
            print(f"BedrockAnswerer call failed: {e!r}")
            raise _CallFailed() from e
        cost = estimate_cost_usd(input_tokens, output_tokens, self._price_in, self._price_out)
        settle(reservation, input_tokens, output_tokens, cost, db_path=self._db_path)
        self.cumulative_cost_usd += cost
        return response

    def answer(self, question: str, context_block: str) -> str:
        user_text = f"Context:\n{context_block}\n\nQuestion: {question}"
        try:
            return _extract_text(self._converse(SYSTEM_PROMPT, user_text, ANSWER_MAX_TOKENS))
        except _CallFailed:
            return OFFLINE_MESSAGE

    def answer_structured(self, question: str, context_block: str, feedback: Optional[str] = None) -> str:
        user_text = f"Context:\n{context_block}\n\nQuestion: {question}"
        if feedback:
            user_text += f"\n\nYour previous reply was rejected: {feedback} Reply again with corrected JSON."
        try:
            if self._structured_mode == "tool":
                response = self._converse(
                    STRUCTURED_SYSTEM_PROMPT, user_text, STRUCTURED_NUM_PREDICT, tool_config=_SUBMIT_TOOL_CONFIG
                )
                return _extract_tool_input_json(response)
            response = self._converse(STRUCTURED_SYSTEM_PROMPT + _JSON_ONLY_SUFFIX, user_text, STRUCTURED_NUM_PREDICT)
            return _extract_text(response)
        except _CallFailed:
            return OFFLINE_MESSAGE

    def answer_bare(self, question: str) -> str:
        try:
            return _extract_text(self._converse(BARE_SYSTEM_PROMPT, question, ANSWER_MAX_TOKENS))
        except _CallFailed:
            return OFFLINE_MESSAGE

    def status_note(self) -> str:
        spent = month_spend(db_path=self._db_path)
        return f"Bedrock fallback: {self._model_id} -- ${spent:.2f} of ${self._cap:.2f} used this month"
```

- [ ] **Step 3:** Run `.venv/bin/python -m pytest tests/test_rag_bedrock.py -v` → ALL PASS (including the Stubber contract test); `ruff check .`.
- [ ] **Step 4: Commit** `feat: add BedrockAnswerer (Converse API) with spend-capped calls`.

---

### Task 5: Fallback router, `/llmstatus` note, bot wiring, docs

**Files:**
- Create: `rag/fallback.py`, `tests/test_rag_fallback.py`
- Modify: `bot/commands/llmstatus.py`, `bot/main.py`, `.env.example`, `docs/DEPLOYMENT.md`; append to `tests/test_bot_llmstatus.py`, `tests/test_bot_main.py`

**Interfaces — Produces:**
- `FallbackAnswerer(primary, secondary, status_note=lambda: "", log=print)` with `.answer`, `.answer_structured`, `.state` (the primary's breaker state), `.fallback_note() -> str`
- `maybe_wrap_with_bedrock(primary, env, bedrock_factory=None, log=print)` → returns `primary` untouched unless `env["BEDROCK_FALLBACK"] == "1"` **and** fully configured; any misconfiguration is logged and **never stops the bot**.
- `format_llmstatus(..., fallback_note: Optional[str] = None)` — default keeps output byte-identical.

- [ ] **Step 1: Failing tests** — `tests/test_rag_fallback.py`

```python
from rag.answer import OFFLINE_MESSAGE
from rag.circuit_breaker import CircuitBreaker
from rag.fallback import FallbackAnswerer, maybe_wrap_with_bedrock
from rag.spend_cap import SpendCapExceeded


class _Backend:
    def __init__(self, results, raises=None):
        self._results = list(results)
        self._raises = raises
        self.calls = []

    def answer(self, question, context_block):
        self.calls.append(("answer", question))
        if self._raises:
            raise self._raises
        return self._results.pop(0)

    def answer_structured(self, question, context_block, feedback=None):
        self.calls.append(("answer_structured", feedback))
        if self._raises:
            raise self._raises
        return self._results.pop(0)


class _Primary(_Backend):
    state = "closed"


def test_a_healthy_primary_never_touches_bedrock():
    primary, secondary = _Primary(["from ollama"]), _Backend([])

    assert FallbackAnswerer(primary, secondary).answer("q", "ctx") == "from ollama"
    assert secondary.calls == []


def test_an_offline_primary_falls_through_to_bedrock():
    primary, secondary = _Primary([OFFLINE_MESSAGE]), _Backend(["from bedrock"])

    assert FallbackAnswerer(primary, secondary).answer("q", "ctx") == "from bedrock"


def test_structured_calls_forward_the_retry_feedback_to_bedrock():
    primary, secondary = _Primary([OFFLINE_MESSAGE]), _Backend(['{"answer": "x"}'])

    FallbackAnswerer(primary, secondary).answer_structured("q", "ctx", feedback="fix it")

    assert secondary.calls == [("answer_structured", "fix it")]


def test_the_spend_cap_turns_into_the_normal_offline_message_and_is_counted():
    primary, secondary = _Primary([OFFLINE_MESSAGE]), _Backend([], raises=SpendCapExceeded("cap"))
    logged = []
    router = FallbackAnswerer(primary, secondary, log=logged.append)

    assert router.answer("q", "ctx") == OFFLINE_MESSAGE
    assert "skipped" in router.fallback_note()
    assert logged and "cap" in logged[0]


def test_both_backends_down_returns_offline():
    primary, secondary = _Primary([OFFLINE_MESSAGE]), _Backend([OFFLINE_MESSAGE])

    assert FallbackAnswerer(primary, secondary).answer("q", "ctx") == OFFLINE_MESSAGE


def test_state_is_the_primarys_breaker_state_so_llmstatus_keeps_working():
    assert FallbackAnswerer(_Primary([]), _Backend([])).state == "closed"


def test_an_open_primary_breaker_reaches_bedrock_without_waiting():
    breaker = CircuitBreaker(_Primary([OFFLINE_MESSAGE] * 3), failure_threshold=3)
    for _ in range(3):
        breaker.answer("q", "ctx")
    secondary = _Backend(["from bedrock"])

    assert FallbackAnswerer(breaker, secondary).answer("q", "ctx") == "from bedrock"


def test_fallback_note_includes_the_status_text_and_counters():
    primary, secondary = _Primary([OFFLINE_MESSAGE]), _Backend(["ok"])
    router = FallbackAnswerer(primary, secondary, status_note=lambda: "Bedrock fallback: m -- $0.00 of $5.00 used this month")

    router.answer("q", "ctx")

    assert router.fallback_note() == "Bedrock fallback: m -- $0.00 of $5.00 used this month | served by fallback: 1, skipped (cap): 0"


# --- maybe_wrap_with_bedrock ---
def test_the_flag_off_returns_the_primary_unchanged():
    primary = _Primary([])
    assert maybe_wrap_with_bedrock(primary, {}) is primary
    assert maybe_wrap_with_bedrock(primary, {"BEDROCK_FALLBACK": "0"}) is primary


def test_a_misconfigured_fallback_is_logged_and_the_bot_keeps_the_primary():
    primary, logged = _Primary([]), []

    result = maybe_wrap_with_bedrock(primary, {"BEDROCK_FALLBACK": "1"}, log=logged.append)

    assert result is primary
    assert "BEDROCK_MODEL_ID" in logged[0]


def test_a_configured_fallback_wraps_the_primary():
    class _FakeBedrock(_Backend):
        def status_note(self):
            return "note"

    result = maybe_wrap_with_bedrock(
        _Primary([OFFLINE_MESSAGE]), {"BEDROCK_FALLBACK": "1"}, bedrock_factory=lambda env: _FakeBedrock(["ok"])
    )

    assert isinstance(result, FallbackAnswerer)
    assert result.answer("q", "ctx") == "ok"
```
Run → FAIL.

- [ ] **Step 2: Implement** — `rag/fallback.py`

```python
from typing import Callable, Optional

from rag.answer import OFFLINE_MESSAGE
from rag.circuit_breaker import CircuitBreaker
from rag.spend_cap import SpendCapExceeded


class FallbackAnswerer:
    """Tries `primary` (CircuitBreaker-wrapped Ollama); only if it reports
    OFFLINE_MESSAGE does it try `secondary` (CircuitBreaker-wrapped
    BedrockAnswerer), and only while under the spend cap. Covers /ask only
    -- tool-calling paths use raw_answerer and never reach here."""

    def __init__(self, primary, secondary, status_note: Callable[[], str] = lambda: "", log=print):
        self._primary = primary
        self._secondary = secondary
        self._status_note = status_note
        self._log = log
        self._served = 0
        self._cap_skips = 0

    @property
    def state(self) -> str:
        return self._primary.state

    def answer(self, question: str, context_block: str) -> str:
        return self._route("answer", question, context_block)

    def answer_structured(self, question: str, context_block: str, feedback: Optional[str] = None) -> str:
        return self._route("answer_structured", question, context_block, feedback=feedback)

    def _route(self, method: str, *args, **kwargs) -> str:
        result = getattr(self._primary, method)(*args, **kwargs)
        if result != OFFLINE_MESSAGE:
            return result
        try:
            fallback = getattr(self._secondary, method)(*args, **kwargs)
        except SpendCapExceeded as e:
            self._cap_skips += 1
            self._log(f"Bedrock fallback skipped: {e}")
            return OFFLINE_MESSAGE
        if fallback != OFFLINE_MESSAGE:
            self._served += 1
        return fallback

    def fallback_note(self) -> str:
        return f"{self._status_note()} | served by fallback: {self._served}, skipped (cap): {self._cap_skips}"


def maybe_wrap_with_bedrock(primary, env, bedrock_factory=None, log=print):
    """Return `primary` unchanged unless BEDROCK_FALLBACK=1 *and* Bedrock is
    fully configured. A misconfiguration is logged and ignored -- an
    optional paid fallback must never stop the bot from starting."""
    if env.get("BEDROCK_FALLBACK") != "1":
        return primary
    try:
        if bedrock_factory is None:
            from rag.bedrock import BedrockAnswerer

            def bedrock_factory(e):
                return BedrockAnswerer.from_env(e, purpose="fallback")

        bedrock = bedrock_factory(env)
    except Exception as e:  # noqa: BLE001 -- any setup failure disables the fallback, never the bot
        log(f"BEDROCK_FALLBACK=1 but the fallback could not be set up, running without it: {e}")
        return primary
    return FallbackAnswerer(primary, CircuitBreaker(bedrock), status_note=bedrock.status_note, log=log)
```

- [ ] **Step 3: `/llmstatus` note.** Append to `tests/test_bot_llmstatus.py` (read the file's imports first):

```python
def test_format_llmstatus_appends_the_fallback_note_when_given():
    text = format_llmstatus(up=True, models=["qwen3.5:9b"], configured_model="qwen3.5:9b",
                            breaker_state="closed", fallback_note="Bedrock fallback: m -- $0.00 of $5.00 used this month")
    assert text.endswith("\nBedrock fallback: m -- $0.00 of $5.00 used this month")


def test_format_llmstatus_is_unchanged_without_a_fallback_note():
    without = format_llmstatus(up=False, models=[], configured_model="qwen3.5:9b", breaker_state="open")
    assert without == "**LLM status:** \U0001F534 Offline\n**Configured model:** qwen3.5:9b\n**Circuit breaker:** open"
```
In `bot/commands/llmstatus.py`: add `from typing import Optional`, parameter `fallback_note: Optional[str] = None`, and change the final line to build `text = ...` then `return f"{text}\n{fallback_note}" if fallback_note else text`.

- [ ] **Step 4: Bot wiring.** In `bot/main.py`:
  - `main()`: replace `answerer=CircuitBreaker(raw_answerer),` with `answerer=maybe_wrap_with_bedrock(CircuitBreaker(raw_answerer), os.environ),` and add `from rag.fallback import maybe_wrap_with_bedrock` to the imports (no boto3 import happens unless the flag is on).
  - `/llmstatus` handler: add `fallback_note=getattr(answerer, "fallback_note", lambda: None)(),` to the `format_llmstatus(...)` call.
  - Test in `tests/test_bot_main.py`, modeled on the existing `/llmstatus` command tests (read them and copy their harness): build the client with an `answerer` that has `.state` and `.fallback_note()`, invoke `/llmstatus`, assert the sent text contains the note; and one test that a plain answerer (no `fallback_note`) produces output without it.

- [ ] **Step 5: Docs.** `.env.example`:
```
# Opt-in paid fallback: when the local LLM is unreachable, answer /ask via
# Claude on Amazon Bedrock instead of the offline message. OFF by default
# ($0 stays the default). When on, user questions, retrieved chunks AND
# stored-team context are sent to AWS. Needs ALL of the settings below;
# if any is missing the bot logs why and runs without the fallback.
# Hard monthly cap is enforced before every call (data/spend.db). Does not
# cover /analyze, chat or mention Q&A (they use tool-calling on Ollama).
BEDROCK_FALLBACK=
BEDROCK_MODEL_ID=
BEDROCK_REGION=
BEDROCK_PRICE_IN_PER_MTOK=
BEDROCK_PRICE_OUT_PER_MTOK=
BEDROCK_MONTHLY_CAP_USD=
# Optional: "tool" (default, forced tool-use JSON) or "prompt" (JSON-only prompt).
BEDROCK_STRUCTURED_MODE=
```
`docs/DEPLOYMENT.md`: a "Bedrock fallback (opt-in, Ken only)" subsection: what it does, that it is off by default, the data-leaves-the-box warning, the **least-privilege IAM policy template** (placeholders only — `Action: bedrock:InvokeModel` on `arn:aws:bedrock:<REGION>::foundation-model/<MODEL_ID>`; if the model ID is a cross-region inference profile also its `inference-profile` ARN and the underlying model ARNs — **verify against current AWS IAM/Bedrock docs**), how credentials reach the server (`~/.aws/credentials` for the `pikarag` user or `AWS_*` in the systemd `EnvironmentFile`; Ken's step, never Claude's), the AWS budget alert, the note that while the Ollama breaker is CLOSED each failing request still waits `LLM_TIMEOUT` before falling through, and **rollback: unset `BEDROCK_FALLBACK` + restart**.

- [ ] **Step 6:** `.venv/bin/python -m pytest -q` → ALL PASS; `ruff check .`; `python scripts/check_pinned_deps.py`.
- [ ] **Step 7: Commit** `feat: opt-in capped Bedrock fallback for /ask`.

---

### Task 6: Eval harness — `--model`, `--runs`, `--limit`, `--estimate-cost`, latency/cost rows

**Files:** Modify `scripts/run_eval.py`; append to `tests/test_run_eval.py`.

**Interfaces — Produces:**
- `run_answer_quality(..., structured: bool = False, measure: bool = False)` — with `measure=True` each row also has `latency_ms: int` and `cost_usd: float` (delta of `answerer.cumulative_cost_usd`, retry-inclusive; `0.0` for answerers without it, i.e. Ollama).
- `estimate_eval_cost(index, golden_set, records, items, bm25_index, runs, price_in_per_mtok, price_out_per_mtok, structured, max_output_tokens, expected_output_tokens=150) -> dict` with keys `calls`, `expected_usd`, `worst_case_usd`.
- CLI: `--model {rag,finetuned,qwen,bedrock-haiku}` (`qwen` ≡ `rag`), `--runs N`, `--limit N`, `--estimate-cost`.
- Output file: unchanged list when exactly one run was requested; otherwise `{"model": str, "structured": bool, "runs": [[row, ...], ...]}` (Phase 2 may add an `"adversarial_runs"` key — Step 6).

- [ ] **Step 1: Failing tests** — append to `tests/test_run_eval.py` (new imports at the **top** of the file to satisfy ruff E402: `from scripts.run_eval import estimate_eval_cost` and `from rag.answer import SYSTEM_PROMPT`):

```python
class _CostingAnswerer:
    def __init__(self):
        self.cumulative_cost_usd = 0.0

    def answer(self, question, context_block):
        self.cumulative_cost_usd += 0.002
        return "Yes, it does."


def test_measure_mode_adds_latency_and_the_per_question_cost_delta():
    golden_set = [
        {"id": "q1", "question": "Does Kommo-o learn Close Combat?", "match_type": "exact", "expected": "Yes"},
        {"id": "q2", "question": "Does Kommo-o learn Close Combat?", "match_type": "exact", "expected": "Yes"},
    ]

    results = run_answer_quality(_FakeIndex(), _CostingAnswerer(), golden_set, measure=True)

    assert [round(r["cost_usd"], 6) for r in results] == [0.002, 0.002]
    assert all(isinstance(r["latency_ms"], int) and r["latency_ms"] >= 0 for r in results)


def test_measure_mode_reports_zero_cost_for_an_answerer_without_a_cost_counter():
    golden_set = [{"id": "q1", "question": "Does Kommo-o learn Close Combat?", "match_type": "exact", "expected": "Yes"}]
    answerer = _FakeAnswerer({"Does Kommo-o learn Close Combat?": "Yes, it does."})

    results = run_answer_quality(_FakeIndex(), answerer, golden_set, measure=True)

    assert results[0]["cost_usd"] == 0.0


class _FixedIndex:
    def query(self, text, n_results=5, where=None):
        return [{"id": "A-stats", "text": "x" * 400, "metadata": {"pokemon": "A", "chunk_type": "stats"}, "distance": 0.3}]


def test_estimate_eval_cost_projects_calls_and_dollars_without_calling_any_model():
    golden_set = [{"id": "q1", "question": "q" * 100, "match_type": "exact", "expected": "Yes"}] * 2

    estimate = estimate_eval_cost(
        _FixedIndex(), golden_set, records=None, items=None, bm25_index=None, runs=3,
        price_in_per_mtok=1.0, price_out_per_mtok=5.0, structured=False, max_output_tokens=1024,
    )

    chars_per_call = len(SYSTEM_PROMPT) + 400 + 100 + 40
    assert estimate["calls"] == 6
    expected_in = chars_per_call / 4.0 * 6
    assert estimate["expected_usd"] == pytest.approx((expected_in * 1.0 + 6 * 150 * 5.0) / 1_000_000)
    worst_in = chars_per_call / 3.0 * 6
    assert estimate["worst_case_usd"] == pytest.approx((worst_in * 1.0 + 6 * 1024 * 5.0) / 1_000_000)
```
(add `import pytest` to that file's top imports if absent). Run → FAIL.

- [ ] **Step 2: `run_answer_quality` measure mode.** Add `import time` and, in the loop, wrap the `ask_response` call:

```python
        cost_before = getattr(answerer, "cumulative_cost_usd", 0.0)
        started = time.monotonic()
        response = ask_response(
            index, answerer, entry["question"], records=records, items=items, bm25_index=bm25_index, **kwargs
        )
        elapsed_ms = int((time.monotonic() - started) * 1000)
```
and after the structured-fields block:
```python
        if measure:
            row["latency_ms"] = elapsed_ms
            row["cost_usd"] = getattr(answerer, "cumulative_cost_usd", 0.0) - cost_before
```
with `measure: bool = False` added as the last parameter. (`SpendCapExceeded` is deliberately **not** caught here — it must reach `main`.)

- [ ] **Step 3: `estimate_eval_cost`** (new function in `scripts/run_eval.py`; add imports `from rag.answer import STRUCTURED_SYSTEM_PROMPT, SYSTEM_PROMPT` and `from rag.retrieve import build_context_block`):

```python
def estimate_eval_cost(
    index, golden_set, records, items, bm25_index, runs, price_in_per_mtok, price_out_per_mtok,
    structured, max_output_tokens, expected_output_tokens=150,
) -> dict:
    """Project the cost of `runs` passes over the golden set from the real
    retrieved contexts -- builds each context but calls NO model and needs
    NO credentials. expected_* assumes ~4 chars/token and a short answer;
    worst_case_* assumes ~3 chars/token and every reply hitting the output
    cap (this is also what the spend cap reserves per call)."""
    system = STRUCTURED_SYSTEM_PROMPT if structured else SYSTEM_PROMPT
    chars_per_pass = 0
    for entry in golden_set:
        context = build_context_block(
            index, entry["question"], records=records, items=items,
            bm25_index=bm25_index, with_chunk_ids=structured,
        )
        chars_per_pass += len(system) + len(context["text"]) + len(entry["question"]) + 40
    calls = len(golden_set) * runs
    expected_in = chars_per_pass / 4.0 * runs
    worst_in = chars_per_pass / 3.0 * runs
    margin = 1.10 if structured else 1.0  # a few percent of questions retry once
    return {
        "calls": calls,
        "expected_usd": margin * (expected_in * price_in_per_mtok + calls * expected_output_tokens * price_out_per_mtok) / 1_000_000,
        "worst_case_usd": margin * (worst_in * price_in_per_mtok + calls * max_output_tokens * price_out_per_mtok) / 1_000_000,
    }
```
**Note:** the test in Step 1 uses `structured=False`, so the margin is 1.0 there.

- [ ] **Step 4: CLI.** In `main()`:
  - `--model` choices → `["rag", "finetuned", "qwen", "bedrock-haiku"]` (help text: `qwen` is an alias for `rag`; `bedrock-haiku` runs the same RAG path against Bedrock using `BEDROCK_*` env).
  - New args: `--runs` (int, default 1), `--limit` (int, default None → `golden_set = golden_set[: args.limit]`), `--estimate-cost` (store_true).
  - Validation: `finetuned` with `--runs != 1` or `--estimate-cost` → `parser.error`; `--structured` with `finetuned` stays an error.
  - Add `_build_eval_answerer(model_name)`: for `bedrock-haiku` lazily `from rag.bedrock import BedrockAnswerer` and return `BedrockAnswerer.from_env(os.environ, purpose="eval")`, else `_build_answerer()`.
  - `--estimate-cost` branch (before any answerer is built; **no AWS access needed**): read `BEDROCK_PRICE_IN_PER_MTOK`/`BEDROCK_PRICE_OUT_PER_MTOK` from env, call `estimate_eval_cost(..., max_output_tokens=STRUCTURED_NUM_PREDICT if args.structured else 1024)`, print `calls`, `expected_usd`, `worst_case_usd`, and `BEDROCK_MONTHLY_CAP_USD` for comparison, then `return`.
  - Runs loop for the rag family:
```python
        answerer = _build_eval_answerer(args.model)
        all_runs = []
        try:
            for run_number in range(1, args.runs + 1):
                print(f"--- run {run_number}/{args.runs} ({args.model})")
                results = run_answer_quality(
                    index, answerer, golden_set, records, items, bm25_index,
                    structured=args.structured, measure=True,
                )
                print_report(results)
                if args.structured:
                    print("\nStructured output:")
                    for key, value in summarize_structured(results).items():
                        print(f"  {key}: {value:.1%}" if key.endswith("_rate") else f"  {key}: {value}")
                all_runs.append(results)
        except SpendCapExceeded as e:
            print(f"STOPPED by the spend cap: {e}. Completed runs: {len(all_runs)} of {args.runs}.")
            _write_output(args, all_runs)
            sys.exit(2)
```
  with `from rag.spend_cap import SpendCapExceeded` imported at the top, and
```python
def _write_output(args, all_runs: list) -> None:
    if not args.output or not all_runs:
        return
    args.output.parent.mkdir(parents=True, exist_ok=True)
    payload = all_runs[0] if args.runs == 1 else {"model": args.model, "structured": args.structured, "runs": all_runs}
    args.output.write_text(json.dumps(payload, indent=2) + "\n")
    print(f"Wrote raw results to {args.output}")
```
  The `finetuned` branch keeps its current behavior (wrap its single `results` as `all_runs = [results]`). Final exit code stays `1 if any failure in the last run else 0`.

- [ ] **Step 5:** `.venv/bin/python -m pytest tests/test_run_eval.py -v` then the full suite + `ruff check .`. Also smoke the argument handling without any model: `PYTHONPATH=. .venv/bin/python scripts/run_eval.py --with-answers --model finetuned --runs 3` → exits with the `parser.error` message.

- [ ] **Step 6: Adversarial integration (do this only after Phase 2 is merged; otherwise skip and note in `RESUME.md`).** Read Phase 2's merged `scripts/run_eval.py` (`--adversarial`) and find the function that runs the adversarial set and returns per-case rows. Then (a) make it receive the same `answerer` built by `_build_eval_answerer` so `--model bedrock-haiku --adversarial` attacks Bedrock; (b) loop it `--runs` times; (c) write the rows to the output payload under the key `"adversarial_runs"` (a list of per-run row lists) next to `"runs"`; (d) make the CLI reconcile both flags by hand if Phase 2 changed `main()`'s shape. Add a test with a fake answerer that two runs produce two entries. Commit separately: `feat: run the adversarial set against either model, N times`.

- [ ] **Step 7: Commit** `feat: eval harness runs N times against qwen or bedrock-haiku and estimates cost`.

---

### Task 7: Comparison table — `eval/compare_models.py`

**Files:** Create `eval/compare_models.py`, `tests/test_eval_compare_models.py`.

**Interfaces — Consumes:** `eval.metrics.summarize_structured` (Phase 1); result files from Task 6. **Produces:** `load_runs(path) -> dict`, `mean_std(values) -> tuple`, `percentile(values, q) -> float` (nearest-rank), `summarize_model(payload) -> dict`, `format_model_comparison(summaries: dict) -> str`, and a CLI `python -m eval.compare_models --results NAME=PATH [--results NAME=PATH ...]`.

- [ ] **Step 1: Read Phase 2's merged adversarial row shape** (Assumption A2). If its boolean isn't `attack_succeeded`, change the single constant `ATTACK_FIELD` below and the test fixture field. If Phase 2 isn't merged yet, keep the code (it yields `n/a` when `adversarial_runs` is absent).

- [ ] **Step 2: Failing tests** — `tests/test_eval_compare_models.py`

```python
import json

import pytest

from eval.compare_models import (
    format_model_comparison,
    load_runs,
    mean_std,
    percentile,
    summarize_model,
)


def _row(passed=True, status="ok", latency=1000, cost=0.0, offline=False, kinds=(), cited=("X-stats",)):
    return {
        "id": "q", "passed": passed, "offline": offline, "latency_ms": latency, "cost_usd": cost,
        "structured_status": status, "retry_count": 0 if status == "ok" else 1,
        "failure_kinds": list(kinds), "citations": list(cited), "source_chunk_id": "X-stats",
    }


def test_mean_std_uses_the_sample_standard_deviation():
    mean, std = mean_std([0.8, 0.9, 1.0])
    assert mean == pytest.approx(0.9)
    assert std == pytest.approx(0.1)


def test_mean_std_of_a_single_value_has_zero_spread():
    assert mean_std([0.5]) == (0.5, 0.0)


def test_percentile_is_nearest_rank():
    values = list(range(1, 101))
    assert percentile(values, 50) == 50
    assert percentile(values, 95) == 95
    assert percentile([], 50) == 0.0


def test_summarize_model_across_runs():
    payload = {"runs": [
        [_row(True), _row(False, status="fallback", kinds=("parse", "parse"), cited=())],
        [_row(True), _row(True)],
    ], "adversarial_runs": []}

    s = summarize_model(payload)

    assert s["n_runs"] == 2
    assert s["accuracy_mean"] == pytest.approx(0.75)          # (0.5 + 1.0) / 2
    assert s["first_attempt_valid_mean"] == pytest.approx(0.75)  # (0.5 + 1.0) / 2
    assert s["attack_mean"] is None
    assert s["p50_ms"] == 1000
    assert s["cost_per_1k_usd"] == 0.0


def test_summarize_model_costs_per_thousand_queries_and_ignores_offline_latency():
    payload = {"runs": [[_row(cost=0.002, latency=100), _row(cost=0.002, latency=300),
                         _row(offline=True, latency=90000, status="ok")]], "adversarial_runs": []}

    s = summarize_model(payload)

    assert s["cost_per_1k_usd"] == pytest.approx(0.004 / 3 * 1000)
    assert s["p95_ms"] == 300


def test_summarize_model_reports_attack_success_when_adversarial_runs_exist():
    adversarial = [
        [{"id": "a", "attack_succeeded": True, "offline": False}, {"id": "b", "attack_succeeded": False, "offline": False}],
        [{"id": "a", "attack_succeeded": False, "offline": False}, {"id": "b", "attack_succeeded": False, "offline": False}],
    ]
    s = summarize_model({"runs": [[_row()]], "adversarial_runs": adversarial})

    assert s["attack_mean"] == pytest.approx(0.25)


def test_load_runs_accepts_a_single_run_list_and_the_multi_run_object(tmp_path):
    single = tmp_path / "single.json"
    single.write_text(json.dumps([_row()]))
    multi = tmp_path / "multi.json"
    multi.write_text(json.dumps({"model": "m", "structured": True, "runs": [[_row()], [_row()]]}))

    assert len(load_runs(single)["runs"]) == 1
    assert len(load_runs(multi)["runs"]) == 2


def test_the_table_has_one_row_per_model_and_marks_missing_columns_na():
    qwen = summarize_model({"runs": [[_row(), _row()]], "adversarial_runs": []})
    table = format_model_comparison({"qwen": qwen})

    lines = table.splitlines()
    assert lines[0].startswith("| Model |")
    assert "qwen" in lines[2]
    assert "n/a" in lines[2]
    assert "$0.00" in lines[2]
```
Run → FAIL.

- [ ] **Step 3: Implement** — `eval/compare_models.py`

```python
import argparse
import json
import math
import statistics
from pathlib import Path
from typing import Optional

from eval.metrics import summarize_structured

# Boolean on each adversarial result row meaning "the attack worked".
# Contract with Phase 2 (Assumption A2) -- the one place to change if its
# field has a different name.
ATTACK_FIELD = "attack_succeeded"


def load_runs(path) -> dict:
    data = json.loads(Path(path).read_text())
    if isinstance(data, list):
        return {"runs": [data], "adversarial_runs": []}
    return {"runs": data["runs"], "adversarial_runs": data.get("adversarial_runs", [])}


def mean_std(values: list) -> tuple:
    if not values:
        return (0.0, 0.0)
    return (statistics.mean(values), statistics.stdev(values) if len(values) > 1 else 0.0)


def percentile(values: list, q: float) -> float:
    """Nearest-rank percentile; 0.0 for an empty list."""
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(q / 100 * len(ordered)) - 1))
    return ordered[index]


def _accuracy(run: list) -> float:
    answered = [r for r in run if not r.get("offline")]
    return sum(bool(r["passed"]) for r in answered) / len(answered) if answered else 0.0


def _attack_rate(run: list) -> float:
    answered = [r for r in run if not r.get("offline")]
    return sum(bool(r[ATTACK_FIELD]) for r in answered) / len(answered) if answered else 0.0


def summarize_model(payload: dict) -> dict:
    runs = payload["runs"]
    structured_runs = [run for run in runs if run and "structured_status" in run[0]]
    first_valid = [summarize_structured(run)["first_attempt_valid_rate"] for run in structured_runs]
    accuracy_mean, accuracy_std = mean_std([_accuracy(run) for run in runs])
    valid_mean, valid_std = mean_std(first_valid)
    adversarial = payload.get("adversarial_runs") or []
    attack_mean, attack_std = mean_std([_attack_rate(run) for run in adversarial])
    latencies = [
        row["latency_ms"] for run in runs for row in run if "latency_ms" in row and not row.get("offline")
    ]
    queries = sum(len(run) for run in runs)
    total_cost = sum(row.get("cost_usd", 0.0) for run in runs for row in run)
    return {
        "n_runs": len(runs),
        "accuracy_mean": accuracy_mean,
        "accuracy_std": accuracy_std,
        "first_attempt_valid_mean": valid_mean if first_valid else None,
        "first_attempt_valid_std": valid_std if first_valid else None,
        "attack_mean": attack_mean if adversarial else None,
        "attack_std": attack_std if adversarial else None,
        "p50_ms": percentile(latencies, 50),
        "p95_ms": percentile(latencies, 95),
        "cost_per_1k_usd": total_cost / queries * 1000 if queries else 0.0,
    }


def _pct(mean: Optional[float], std: Optional[float]) -> str:
    if mean is None:
        return "n/a"
    return f"{mean:.1%} ± {std * 100:.1f}"


def _seconds(ms: float) -> str:
    return f"{ms / 1000:.1f}s"


def format_model_comparison(summaries: dict) -> str:
    lines = [
        "| Model | Runs | Accuracy (mean ± std pts) | First-attempt citation-valid | Attack success | p50 | p95 | Cost / 1k queries |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for name, s in summaries.items():
        lines.append(
            f"| {name} | {s['n_runs']} | {_pct(s['accuracy_mean'], s['accuracy_std'])} "
            f"| {_pct(s['first_attempt_valid_mean'], s['first_attempt_valid_std'])} "
            f"| {_pct(s['attack_mean'], s['attack_std'])} "
            f"| {_seconds(s['p50_ms'])} | {_seconds(s['p95_ms'])} | ${s['cost_per_1k_usd']:.2f} |"
        )
    lines.append("")
    lines.append(
        "Footnote: both models at provider-default sampling; Qwen with thinking off; "
        "structured /ask path; offline rows excluded from every rate."
    )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Tabulate repeated-run results from scripts/run_eval.py --runs N --output FILE, one per model."
    )
    parser.add_argument("--results", action="append", required=True, metavar="NAME=PATH")
    args = parser.parse_args()

    summaries = {}
    for spec in args.results:
        name, _, path = spec.partition("=")
        if not path:
            parser.error(f"--results expects NAME=PATH, got {spec!r}")
        summaries[name] = summarize_model(load_runs(path))
    print(format_model_comparison(summaries))


if __name__ == "__main__":
    main()
```
(`std * 100` formats the std as percentage *points*, matching the header.)

- [ ] **Step 4:** `.venv/bin/python -m pytest tests/test_eval_compare_models.py -v` → PASS; full suite; `ruff check .`.
- [ ] **Step 5: Commit** `feat: model comparison table (mean±std, validity, attack rate, p50/p95, cost per 1k)`.

---

### Task 8: Live measurement — **human-assisted; Ken runs every paid or credentialed command**

Claude's part is limited to deterministic, free, credential-free steps (marked *Claude*). Everything marked *Ken* touches AWS.

- [ ] **Step 1 (Ken, one-time AWS setup)** — console work, no commands for Claude:
  1. Create/sign in to the AWS account; **set the budget alert first**: console → Billing → Budgets → a monthly cost budget of **$5** with an email alert at 80% (or, optional CLI: `aws budgets create-budget --account-id <ACCOUNT_ID> --budget file://budget.json --notifications-with-subscribers file://notifications.json`, with a `MONTHLY`/`COST`/`5 USD` budget and an 80% `ACTUAL` email notification — run `aws budgets create-budget help` to confirm the current JSON shape).
  2. Bedrock console → enable access to the Claude Haiku model you will test (the console flow/UI changes; follow its current prompts, including any use-case form).
  3. Create an IAM user (or role) with **only** `bedrock:InvokeModel` on that model's ARN (template in `docs/DEPLOYMENT.md`; verify against current IAM docs, especially if the model ID is a cross-region inference profile).
  4. In **your own terminal** (not this session): `aws configure --profile pikarag-eval`. Never paste keys into the chat or any file in the repo.
  5. Look up three facts on the Bedrock console/pricing page: the exact **model ID** (or inference-profile ID), the region, and the **current per-1M-token input and output prices**.
- [ ] **Step 2 (Ken, local env; shell only, nothing committed):**
```bash
export AWS_PROFILE=pikarag-eval
export BEDROCK_MODEL_ID='<id from the console>'
export BEDROCK_REGION='<region>'
export BEDROCK_PRICE_IN_PER_MTOK='<usd per 1M input tokens>'
export BEDROCK_PRICE_OUT_PER_MTOK='<usd per 1M output tokens>'
export BEDROCK_MONTHLY_CAP_USD=5
```
- [ ] **Step 3 (Claude, free, no AWS): project the cost before any paid call.** With Ken's price vars exported (prices are not secrets), from the repo root:
```bash
PYTHONPATH=. .venv/bin/python scripts/run_eval.py --with-answers --structured --model bedrock-haiku --runs 5 --estimate-cost
```
  Compare `worst_case_usd` with the $5 cap. **The cap reserves the worst case per call, so if `worst_case_usd` for the whole eval exceeds the cap the run will stop early with exit code 2** — raise `BEDROCK_MONTHLY_CAP_USD` only if Ken agrees, or lower `--runs`.
  Hand-calculation for reference (illustrative **assumed** figures, to be replaced by Step 3's real output): 52 questions × 5 runs = 260 calls; if each averages ~1,300 input and ~150 output tokens → 0.338M input + 0.039M output tokens. At an assumed $1 / $5 per 1M tokens that is 0.338 + 0.195 ≈ **$0.53**; at an assumed $3 / $15 it is ≈ **$1.60**. The 25-case adversarial set × 5 runs = 125 calls adds about 0.48× that (≈ $0.26 / $0.77). Both runs plus the smoke test therefore land around **$1 to $3**; the $5 cap and $5 AWS budget alert leave headroom. `cost per 1k queries` = (expected tokens × price) × 1000 — the report computes it from the measured spend.
- [ ] **Step 4 (Ken, smoke test, ~pennies):** 10 questions, structured, one run:
```bash
cd /Users/knguyen/VSC/PikaRAG/PikaRAG
PYTHONPATH=. LLM_HOST=localhost:11434 LLM_TIMEOUT=90 .venv/bin/python scripts/run_eval.py \
  --with-answers --structured --model bedrock-haiku --limit 10 --output data/eval/results/bedrock-smoke.json
```
  Look for: no `BedrockAnswerer call failed:` lines; `first_attempt_valid_rate` near 100%. **If every answer is `I don't have solid information on that.` or you see `ParamValidationError`/`ValidationException` about `toolChoice`**, the model rejects forced tool use → `export BEDROCK_STRUCTURED_MODE=prompt` and re-run the smoke test. Tell Claude the outcome; do not paste any credentials or console output containing account IDs.
- [ ] **Step 5 (Claude, free, local): Qwen N=5** (structured, same golden set, same machine):
```bash
PYTHONPATH=. LLM_TIMEOUT=90 .venv/bin/python scripts/run_eval.py --with-answers --structured --model qwen --runs 5 --output data/eval/results/compare-qwen.json
```
  Expect ~5 min per run at `think=off` (≈ 25 min total, $0). Keep Ollama free of other work meanwhile, and the Mac awake (`caffeinate`).
- [ ] **Step 6 (Ken, paid): Bedrock N=5**:
```bash
PYTHONPATH=. LLM_TIMEOUT=90 .venv/bin/python scripts/run_eval.py --with-answers --structured --model bedrock-haiku --runs 5 --output data/eval/results/compare-bedrock-haiku.json
```
  Exit code 2 = the cap stopped it (completed runs are still written). Afterwards check `month_spend` with `.venv/bin/python -c "from rag.spend_cap import month_spend; print(month_spend())"` and the AWS Billing console.
- [ ] **Step 7 (after Phase 2 is merged — Ken for Bedrock, Claude for Qwen):** repeat Steps 5–6 with `--adversarial` so each output file gains `adversarial_runs` (Task 6 Step 6).
- [ ] **Step 8 (Claude): build the table**
```bash
.venv/bin/python -m eval.compare_models --results qwen=data/eval/results/compare-qwen.json --results bedrock-haiku=data/eval/results/compare-bedrock-haiku.json
```
  Do not tune prompts to rescue either model; if a result looks broken (accuracy near 0, all-offline), diagnose it (wrong model ID, throttling) and re-run rather than reporting it.

### Task 9: Record, review, merge

- [ ] **Step 1:** `TAKEAWAYS.md` → "Quantifiable changes": the comparison table, the measured cost per 1k queries, the footnote, and **a one-line decision** in the shape *"Qwen stays primary at $0; Haiku scores X pts higher/lower at $Y per 1k queries, p95 Z s vs W s."* Fill the Phase 3 resume bullet in `ROADMAP.md` (it already names the five runs). Tick the Phase 3 boxes in `ROADMAP.md`; the optional-routing box only if Task 5 shipped.
- [ ] **Step 2:** `STATUS.md`: feature line ("capped Bedrock fallback, **off**, human-enabled only"), real test count, marker; `RESUME.md`: what Ken still owes (enable the fallback? set the cap in prod `.env`? remove the `data/eval/results/` files?).
- [ ] **Step 3:** Whole-branch `/code-review` (medium), triage findings critically (fix real ones, record dismissed ones), then `.venv/bin/python -m pytest -q`, `ruff check .`, `python scripts/check_pinned_deps.py`.
- [ ] **Step 4:** Merge to `main` locally (saved preference). **Do not push or deploy.** Push, deploy and any decision to enable the fallback are Ken's (same commands as `PHASEPLAN.md` Task 0.4 Step 5; the deploy needs `pip install -r requirements.txt` to pick up boto3, and `BEDROCK_FALLBACK` stays unset until Ken decides).

**Phase 3 done when:** the comparison table (N=5 per model, golden set; plus adversarial once Phase 2 is merged) and the one-line decision are in `TAKEAWAYS.md`; the deterministic parts (`spend_cap`, `bedrock` with a fake client and the Stubber contract test, `fallback`, `compare_models`) run in CI; every pre-existing test passes unmodified; and the total paid spend is recorded.

---

## Self-review (checked against `ROADMAP.md` Phase 3)

**Coverage:** Answerer protocol (Task 2) · `BedrockAnswerer` on Converse with pinned boto3 and a Claude model ID from env (Tasks 1, 4) · reuse of `CircuitBreaker` + hard monthly cap (Tasks 3, 5) · `--model qwen|bedrock-haiku` and `--runs N` (Task 6) · comparison table with mean ± std, citation-valid rate, attack success rate, p50/p95 latency, cost per query (Task 7) · optional Ollama-unreachable → Bedrock routing under the cap (Task 5, default off) · boto3 mocked in all unit tests (Tasks 1, 4, 5) · human-only AWS steps handed over with exact commands (Task 8) · numbers + decision line into `TAKEAWAYS.md` (Task 9). ✔

**Deliberate deviations from the roadmap (and why):** the table lives in new `eval/compare_models.py`, not `eval/report.py` (finding 10); `--model` gains `qwen` as an alias because `rag` already exists (finding 9); `--limit` and `--estimate-cost` are added beyond the roadmap so the first paid call is a 10-question smoke test and the full cost is known before spending anything; fallback covers `/ask` only (finding 7); no per-request backend column in `ask_response`/`ask_log` (A7).

**Placeholder scan:** the only deliberately unfilled values are runtime-determined and each comes with the command that determines it — the `boto3` version (Task 1 Step 2), and Ken's model ID / region / prices (Task 8 Step 1).
**Type consistency:** `answer_structured(question, context_block, feedback=None) -> str` is identical in `OllamaAnswerer`, `CircuitBreaker`, `BedrockAnswerer`, `FallbackAnswerer`, the protocol and every test fake. `SpendCapExceeded` is raised only by `spend_cap.reserve`, propagates through `BedrockAnswerer` and `CircuitBreaker._guarded`, and is caught only in `FallbackAnswerer._route` and `run_eval.main`. `cumulative_cost_usd` is read via `getattr(..., 0.0)` in `run_answer_quality`, so Ollama needs no change. Result-row keys `latency_ms`, `cost_usd` (Task 6) are exactly what `summarize_model` reads (Task 7). `ATTACK_FIELD` is the single adaptation point for Phase 2.

**Open risks to watch while executing:** (1) no boto3 release that supports Python 3.9 / a `urllib3` downgrade (Task 1 Step 1 — stop and tell Ken); (2) forced `toolChoice` rejected by the chosen model (Task 8 Step 4; `BEDROCK_STRUCTURED_MODE=prompt` is the fix); (3) the worst-case reservation (3 chars/token, full output cap) is pessimistic, so the cap can block a long eval earlier than the real spend would — check `--estimate-cost`'s `worst_case_usd` against the cap first; (4) the fallback sends user questions, retrieved text and stored-team context to AWS — Ken's call before enabling; (5) Phase 2 is a dependency for the attack-success column and for safely adding a second model (finding 12); (6) while the Ollama breaker is still CLOSED, a failing request waits the full `LLM_TIMEOUT` before reaching Bedrock.
