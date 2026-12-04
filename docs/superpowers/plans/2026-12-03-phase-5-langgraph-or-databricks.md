# Phase 5 (pick ONE): LangGraph engine for `/analyze` **or** Databricks data-quality layer — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. **Build exactly one option.** Ken picks (see "Decision"); do not start either option before he does.

**Goal:** Close ROADMAP Phase 5 with one measured, resume-ready result: either (A) the same `/analyze` tool-calling loop re-expressed as a LangGraph graph and compared head-to-head with the hand-rolled loop, or (B) the pipeline's data loaded into Delta tables on Databricks with portable SQL data-quality checks and a regulation-change query.

**Architecture:** Both options are purely additive and sit behind new modules/flags. **A** adds `bot/analyze_graph.py` (nodes that mirror `OllamaAnswerer.answer_with_tools` one-for-one, plus an evidence-motivated "retry on empty answer" edge), loaded lazily behind `ANALYZE_ENGINE=langgraph`, a separate optional dependency file and CI workflow because LangGraph needs Python ≥ 3.10 and this project's CI is 3.9, and an engine-neutral grading module that CI can test. **B** adds `pipeline/export_tables.py` (flatten processed data to CSV), a set of ANSI-subset `.sql` check files that run **unchanged** on both stdlib `sqlite3` (CI) and Spark SQL (Databricks), and a human-run Databricks setup script.

**Tech Stack:** Python 3.9 (CI) / 3.11 (Option A side environment only), pytest, ruff; A: `langgraph==1.2.25`; B: stdlib `sqlite3`/`csv` (no new Python dependency), Databricks Free Edition (Spark SQL, Delta, Unity Catalog volumes).

**Spec:** `ROADMAP.md` → "Phase 5 (optional) — pick ONE". Format and conventions follow `PHASEPLAN.md`. Phase 1 (`rag/structured.py`, `STRUCTURED_ASK`, 52-entry golden set) has shipped; Phases 2–4 are planned in parallel — the contracts this plan relies on are listed under Global Constraints.

## Global Constraints

Copied from `ROADMAP.md` and `PHASEPLAN.md`, plus constraints found while researching this phase:

- Production keeps self-hosted Ollama `qwen3.5:9b` at **$0/query**. No fine-tuning (2026-09-21 decision). Nothing in this plan may add a recurring cost.
- **Purely additive.** Every existing test passes **unchanged**; new tests are added, never edited. New behavior sits behind new params/flags/modules. Where an existing function gains a parameter, call sites that are stubbed with fixed signatures in existing tests must keep working — the pattern is: pass the new kwarg **only when the flag is on** (this is exactly why `STRUCTURED_ASK` plumbing passes `structured=True` conditionally; 3+ existing tests in `tests/test_bot_main.py` stub `analyze_response_async` with fixed signatures).
- Every new dependency is `==`-pinned with a `#` comment on the line directly above (`scripts/check_pinned_deps.py`).
- **CI has no Ollama, no Databricks, no AWS.** Deterministic logic gets CI tests; live runs are on-demand scripts.
- **CI runs Python 3.9.** `main` CI stays on `ubuntu-24.04` + Python 3.9 (pinned in commit `a423439`; `ubuntu-latest` has no 3.9 build). No `X | None`, no `match`, no `list[str]` in Pydantic annotations. Plain `list[dict]` in signatures is already used here and is fine.
- Ruff rules `E4, E7, E9, F`: no unused imports, no bare `except:`, **no assigned lambdas (E731)** — use `def`. Imports after `pytest.importorskip(...)` need `# noqa: E402`.
- **Human-only actions (Ken):** creating a Databricks account/workspace, any token or credential, uploading data, running SQL in Databricks, deploying to Oracle, `pip install` on the server, editing `/opt/pikarag/.env`, restarting `pikarag-bot.service`, flipping any flag, `git push`. Claude never handles, prints or requests credentials. Claude may do **read-only** inspection of production; it never writes there.
- Phase 2 contract this plan consumes (planned in parallel; **neither option depends on it landing first**): `bot/tool_guard.py` → `validate_tool_arguments(name, arguments) -> dict` raising `ToolArgumentError(ValueError)`; `data/eval/adversarial_set.json`; `scripts/run_eval.py --adversarial`. Because the guard is applied inside `build_tool_dispatch`, and both engines call the same dispatch, Option A inherits it for free — a `ToolArgumentError` is a `ValueError`, which both loops already map to the malformed-call fallback.
- **File-conflict rule:** Phases 2 and 3 both edit `scripts/run_eval.py`. This plan **does not touch it** (Option A uses a new `scripts/compare_analyze_engines.py`) so the phases can merge in any order.
- Measure before and after: record the native-engine baseline **before** the graph engine runs a single case.
- Commit trailer on every commit: `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`. Merge finished branches to `main` locally without the finishing menu (saved preference). **Do not push or deploy** without Ken's go-ahead. Do not start Phase 4/other work in the same session without checking in.

## Findings from reading the code and the vendors' docs

1. **LangGraph requires Python ≥ 3.10 — a major finding.** Verified by installing it in a throwaway 3.11 venv: `langgraph 1.2.25`, `Requires-Python: >=3.10`, runtime deps `langchain-core>=1.4.7`, `langgraph-checkpoint>=4.3.0`, `langgraph-prebuilt>=1.1.3`, `langgraph-sdk>=0.4.6`, `pydantic>=2.7.4`, `xxhash>=3.5.0`. The repo `.venv` is Python 3.9.6 and CI is 3.9, so it **cannot** go in `requirements.txt` (the main CI job would fail at `pip install`). Consequences, all handled in Option A: a separate `requirements-langgraph.txt`, a separate optional workflow on Python 3.11, tests that skip cleanly on 3.9 (`pytest.importorskip`, verified: the prototype module reports `1 skipped` on 3.9), a lazily-imported graph module, and an explicit `==` pin so pip on 3.9 errors instead of silently resolving an old 0.x release. Python 3.11 is available on this Mac (`/opt/homebrew/bin/python3.11`); **the Oracle server's Python version is unverified** — Task A1 has a read-only check for Ken, and the flag degrades to the native engine if LangGraph can't be imported.
2. **The hand-rolled loop is small and fully specified**, so the comparison is fair: `OllamaAnswerer.answer_with_tools` (`rag/answer.py`) makes up to `max_rounds=4` `/api/chat` calls with `tools`, dispatches each `tool_calls` entry, appends `{"role":"tool"}` results, and on hitting the cap makes one more call **without** tools after a "Give your best final answer now…" user message. Any bad call (non-dict function, unparseable string arguments, unknown tool name, non-dict arguments, or the dispatch raising `KeyError`/`TypeError`/`ValueError`) returns the sentinel `MALFORMED_TOOL_CALL_MESSAGE`, and `bot/agentic.py::analyze_response_async` then degrades to a plain `ask_response_async`. Network/parse failures return `OFFLINE_MESSAGE`. The graph below reproduces each of those exits as a node or edge.
3. **A graph node needs one step of the model, but `OllamaAnswerer` only exposes whole loops.** So Option A adds a small additive method `OllamaAnswerer.chat_step(messages, tools=None) -> Optional[dict]` (one `/api/chat` call, `None` on network failure). The native loop is not refactored — "existing tests pass unchanged".
4. **Empty replies are a real, measured failure mode of this model.** In the Phase 1 baseline, 7 of the 11 unstructured `/ask` failures were **empty answers** from `qwen3.5:9b` with default thinking (the thinking budget swallows `num_predict`). `answer_with_tools` sets no `think` option, so `/analyze` very likely has the same failure. That is the evidence behind the graph's one deliberate behavioral difference — a `validate` node that retries once when the answer is empty — and the eval reports `empty_answer_rate` per engine so the effect is visible rather than hidden. (Independent of Phase 5: `think: false` on the native loop would probably also fix it; that is a production behavior change, so it is noted for Ken, not done here.)
5. **No existing eval covers `/analyze`.** The 52-entry golden set grades `/ask` retrieval answers. Option A therefore creates a small tool-use set (`data/eval/analyze_set.json`, 10 cases). Expected damage strings in it were generated from the real calculator on the current data (e.g. `Garchomp's Earthquake vs Incineroar: 156-186 damage (91.76%-109.41%) (KO chance).`), and a CI test keeps them honest if data refreshes.
6. **Databricks Free Edition (checked 2026-12-03 against the vendor docs; re-verify in Task B1):** free, **serverless-only**; **one SQL warehouse, 2X-Small**; max 5 concurrent job tasks; one workspace/one metastore; **no commercial use**; no SLA; **inactive accounts may be deleted**; **outbound internet access is restricted** (so Databricks cannot fetch PokeAPI/Pikalytics itself — data must be uploaded); Python and SQL only (no R/Scala); Unity Catalog on by default. Files go in through the UI (Add data → Upload files to volume) or, programmatically, the Databricks SDK/CLI — which needs a **personal access token = a credential, so Ken-only**. `read_files()`/`spark.read.csv` + `CREATE TABLE … AS SELECT` create Delta tables.
7. **The "usage trend across regulation changes" in ROADMAP Option B is not honestly buildable from current data.** There is exactly **one** Pikalytics usage snapshot (208 species, generated 2026-09-04 from format `battledataregmbs3`, i.e. regulation M-B S3). `data/processed/pikalytics_usage.json` is overwritten on refresh (git history has only two commits of it), and M-C has no ranked format code yet (`fetch_pikalytics.py` comment; Farfetch'd/Sirfetch'd). What *is* real: the **legal-list change M-B → M-C** (315 → 345; the M-B file is recoverable from git: `5545e28^:data/source/legal_pokemon_m-b.json`) and **usage coverage per regulation** (208/315 = 66.0% for M-B, 208/345 = 60.3% for M-C). Option B builds those, adds a `snapshot_label` column so future snapshots append, and does **not** invent a trend line.
8. **Prototype results (run against the real repo data before writing this plan):** 7 portable SQL checks → 6 pass with 0 violations; `pokemon_have_abilities` returns **3 real findings** — `Golisopod`, `Mega Golisopod`, `Mega Baxcalibur` have no abilities in `pokemon_records.json` (root cause not investigated; likely an ability-slug gap in `pipeline/build_records.py`). 13 usage rows have `usage_pct = 0.0` (kept legal: range is `[0,100]`). Item/ability shares per species sum to ≤ 100.1; the check threshold is 100.5. Regulation diff: **+30 species added, 0 removed** (M-B → M-C). Two portability gotchas were found and fixed *in the prototype*: CSV values must be loaded with typed columns (otherwise `usage_pct > 100` compares text), and `usage`/`type` were renamed (`pokemon_usage`, `move_type`) to dodge Spark SQL keyword risk.
9. **Pin checker only reads `requirements.txt`** (`scripts/check_pinned_deps.py`, `REQUIREMENTS_PATH`). Option A extends it additively (optional path args) so `requirements-langgraph.txt` is held to the same rule.

## Assumptions made (flag if wrong)

- Ken chooses one option; the other plan stays on the shelf unexecuted.
- The posting lines for Phase 5 are **not listed in `ROADMAP.md`** (unlike Phases 1–4). The fit column below is inferred from the roadmap's framing ("LLM agents for an enterprise data platform"). Ken knows the actual posting and should weigh that over my inference.
- Option A's default for production stays `native`; `langgraph` is opt-in and only for a server whose Python can import it.
- Option A's eval uses the tool-free-of-user-state tools only (`run_damage_calc`, `get_usage_stats`); `get_stored_team` reads per-user SQLite state and is out of scope for a repeatable eval.
- Option B's regulation labels sort lexicographically (`M-B < M-C`); the "current regulation" is `MAX(regulation)` in `legal_list`. Revisit when a label stops sorting (e.g. `N-A` still works; `M-10` would not).

---

# Decision: which option?

| Criterion | A — LangGraph engine for `/analyze` | B — Databricks Delta + SQL checks |
|---|---|---|
| **Cost** (priority: $0) | $0 (open source) | $0 (Free Edition) but quota-limited, **non-commercial use only**, no SLA, inactive accounts may be deleted. Fine for a personal portfolio project; Ken should read the current terms (Task B1). |
| **New dependencies / infra** | `langgraph` + `langchain-core` + ~4 more, **Python ≥ 3.10 side environment**, one extra optional CI workflow, server Python unverified | **No new Python dependency**; needs a Databricks account and ~3 human-run steps |
| **Effort** | 10 tasks, ~10–14 h incl. ~60–90 min of live eval | 8 tasks, ~7–10 h incl. ~1–2 h of human steps |
| **Who can run it** | Almost everything is Claude + this Mac's Ollama (same as Phase 1) | Claude builds and CI-tests everything **except** the Databricks run, which only Ken can do |
| **What it measures** | A real A/B: pass rate (mean ± std over 3 runs), tool-call correctness, fallback rate, empty-answer rate, p50/p95 latency, on both engines, same model, same cases | Counts, not model metrics: N checks, violations found (already: 3 real data issues), legal-list diff (+30/−0), usage coverage (66.0% → 60.3%) |
| **Risk** | Python-version split (mitigated: lazy import, separate env/CI, graceful fallback); 10-case set is small so pass-rate differences will be noisy — the plan reports std and doesn't gate on it | Spark-SQL dialect surprises (mitigated: ANSI-subset SQL, verified on SQLite, one human verification run); Free-Edition limits/terms drift |
| **Fit to the posting** *(inferred)* | "LLM agents" — an agent framework comparison against a hand-rolled loop | "enterprise data platform" — Delta/Spark SQL/data quality |
| **Reuses what exists** | Eval discipline from Phase 1, tool dispatch, Phase 2 guard (free) | `pipeline/validate.py` ideas, processed data |
| **Overlap with existing code** | None — new capability | Moderate — `pipeline/validate.py` already does referential checks in Python; B's novelty is the portable SQL + Delta, not the checks themselves |

**Recommendation: Option A (LangGraph).** It produces the stronger, more defensible number (a controlled same-model comparison with variance), it is almost entirely executable by Claude plus this Mac with **no external account**, and it exercises the repo's eval-first habits. The cost is a Python-version side environment, which this plan quarantines.

**Pick B instead if** the posting's weight is on the data-platform side more than agents, if Ken doesn't want a second Python environment, or if he wants the lowest technical risk — B has no Python split and has already surfaced real findings in prototype. **Pick neither** is also legitimate: the phase is optional.

Ken's call. Both plans below are complete and independent.

---

# OPTION A — LangGraph engine for `/analyze`

## Option A: File Structure

| File | Action | Responsibility |
|---|---|---|
| `requirements-langgraph.txt` | Create | Pinned optional deps (Python ≥ 3.10 only) |
| `scripts/check_pinned_deps.py` | Modify (additive) | Accept optional file paths; default unchanged |
| `rag/answer.py` | Modify (additive) | `OllamaAnswerer.chat_step()` — one `/api/chat` step |
| `eval/analyze_eval.py` | Create | Engine-neutral grading + summary (py3.9-safe) |
| `data/eval/analyze_set.json` | Create | 10 tool-use eval cases |
| `scripts/compare_analyze_engines.py` | Create | On-demand live A/B runner (needs LangGraph env) |
| `bot/analyze_graph.py` | Create | The LangGraph graph (Python ≥ 3.10) |
| `bot/agentic.py` | Modify (additive) | `engine` param + lazy `_load_graph_runner` |
| `bot/main.py` | Modify (additive) | `ANALYZE_ENGINE` flag plumbing |
| `.env.example`, `docs/DEPLOYMENT.md` | Modify | Document the flag and the server-Python caveat |
| `.github/workflows/langgraph.yml` | Create | Optional Python 3.11 job for the graph tests |
| `tests/test_check_pinned_deps_paths.py`, `tests/test_analyze_eval.py`, `tests/test_analyze_set.py`, `tests/test_analyze_graph.py` | Create | Unit tests |
| `tests/test_rag_answer.py`, `tests/test_bot_agentic.py`, `tests/test_bot_main.py` | Append tests only | Coverage for modified modules |
| `TAKEAWAYS.md`, `ROADMAP.md`, `STATUS.md` | Modify | Measured numbers, ticks, state |

Test commands: main env `.venv/bin/python -m pytest -q` (3.9; graph tests skip). Graph env: `.venv311/bin/python -m pytest -q` (3.11).

## Option A tasks

### Task A1: Environment, baseline of the *problem*, and the server-Python check

**Files:** none changed except a local, git-ignored `.venv311/`.

- [ ] **Step 1: Create the Python 3.11 side environment** (local only; do not touch `.venv`):

```bash
cd /Users/knguyen/VSC/PikaRAG/PikaRAG
/opt/homebrew/bin/python3.11 -m venv .venv311
.venv311/bin/pip install -q --upgrade pip
.venv311/bin/pip install -r requirements.txt 2>&1 | tail -5
```
Expected: installs cleanly. **If it fails** (most likely candidate: the pinned `torch`/`transformers` set has no Python 3.11 wheel on this platform), STOP and tell Ken: the optional CI job in Task A8 then installs only the light subset (`requests`, `pydantic`, `pytest`, `langgraph`) and the plan's conftest-import risk must be re-checked. Do not "fix" the main pins.

- [ ] **Step 2: Add the venv to `.gitignore`:** append `.venv311/` on its own line. Verify `git check-ignore .venv311/x` prints the path.

- [ ] **Step 3: Resolve and verify the LangGraph pin**

```bash
.venv311/bin/pip install "langgraph==1.2.25" 2>&1 | tail -3
.venv311/bin/python -c "import importlib.metadata as m; print(m.version('langgraph'), m.metadata('langgraph')['Requires-Python'])"
```
Expected: `1.2.25 >=3.10`. If 1.2.25 is unavailable, use the version `pip index versions langgraph` reports as latest and substitute it everywhere below.

- [ ] **Step 4: Confirm 3.9 cannot silently pick an old release**

```bash
.venv/bin/pip download "langgraph==1.2.25" --no-deps -d /tmp/lg-probe 2>&1 | tail -2; rm -rf /tmp/lg-probe
```
Expected: an error mentioning `Requires-Python >=3.10` (this proves the exact `==` pin is what protects the 3.9 environment).

- [ ] **Step 5: Server Python — read-only, for Ken to run or approve Claude to run read-only:**

```bash
ssh -i ~/.ssh/pikarag-oci.key ubuntu@<server-ip> "sudo -u pikarag /opt/pikarag/.venv/bin/python --version"
```
Record the result in the plan's Task A10 notes. If it is < 3.10, the flag can only ever be a local/portfolio feature unless Ken upgrades the server venv (his decision; out of scope here) — the code already falls back to the native engine (Task A7).

- [ ] **Step 6: Commit** `.gitignore` only: `chore: ignore the optional Python 3.11 venv`.

### Task A2: Optional dependency file + extend the pin checker

**Files:** Create `requirements-langgraph.txt`, `tests/test_check_pinned_deps_paths.py`; Modify `scripts/check_pinned_deps.py`.

- [ ] **Step 1: Failing test** — `tests/test_check_pinned_deps_paths.py`

```python
from scripts.check_pinned_deps import main


def test_main_checks_extra_files_passed_as_arguments(tmp_path):
    bad = tmp_path / "extra.txt"
    bad.write_text("somepkg==1.0\n")

    assert main([str(bad)]) == 1


def test_main_accepts_an_extra_file_whose_pins_are_commented(tmp_path):
    good = tmp_path / "extra.txt"
    good.write_text("# why we pin it\nsomepkg==1.0\n")

    assert main([str(good)]) == 0


def test_main_with_no_arguments_still_checks_requirements_txt_only():
    assert main([]) == 0
```
Run: `.venv/bin/python -m pytest tests/test_check_pinned_deps_paths.py -v` → FAIL (`main()` takes no argument).

- [ ] **Step 2: Implement** — in `scripts/check_pinned_deps.py` replace `main` (keep every other line):

```python
def main(extra_paths=None) -> int:
    paths = [REQUIREMENTS_PATH] + [Path(p) for p in (extra_paths or [])]
    failed = False
    for path in paths:
        undocumented = find_undocumented_pins(path.read_text().splitlines())
        if undocumented:
            failed = True
            print(f"Pinned dependencies missing an explanatory comment in {path.name}:", file=sys.stderr)
            for dep in undocumented:
                print(f"  - {dep}", file=sys.stderr)
    if failed:
        print(
            "\nAdd a comment line directly above each pin explaining why it's "
            "pinned (see the torch pin in requirements.txt for the pattern).",
            file=sys.stderr,
        )
        return 1
    return 0
```
and change the bottom to `sys.exit(main(sys.argv[1:]))`. (Read the file first; `if __name__ == "__main__":` currently calls `main()`.)

- [ ] **Step 3: Create `requirements-langgraph.txt`**

```
# Optional, Python >= 3.10 ONLY (LangGraph 1.x requires it; the project's main
# CI and .venv are 3.9, so this must never be merged into requirements.txt).
# Used by bot/analyze_graph.py behind ANALYZE_ENGINE=langgraph. Exact pin so
# pip on 3.9 errors out instead of resolving a legacy 0.x release.
langgraph==1.2.25
```
- [ ] **Step 4:** Run `.venv/bin/python -m pytest tests/test_check_pinned_deps_paths.py -v` → PASS; `.venv/bin/python scripts/check_pinned_deps.py requirements-langgraph.txt; echo $?` → `0`; `.venv/bin/ruff check .` → clean; full suite still green.
- [ ] **Step 5: Commit** `feat: pin checker accepts extra requirement files; add optional langgraph requirements`.

### Task A3: `OllamaAnswerer.chat_step`

**Files:** Modify `rag/answer.py`; append to `tests/test_rag_answer.py`.

**Produces:** `OllamaAnswerer.chat_step(messages: list, tools: Optional[list] = None) -> Optional[dict]` — the assistant `message` dict from one `/api/chat` call, or `None` on network/parse failure.

- [ ] **Step 1: Failing tests** — append (reuses `_FakeOllamaClient`, `requests` already imported there):

```python
def test_chat_step_returns_the_assistant_message_and_sends_tools():
    message = {"role": "assistant", "content": "hi", "tool_calls": [{"function": {"name": "t", "arguments": {}}}]}
    client = _FakeOllamaClient(response_json={"message": message})
    answerer = OllamaAnswerer(host="h:11434", client=client)

    result = answerer.chat_step([{"role": "user", "content": "q"}], tools=[{"type": "function"}])

    assert result == message
    sent = client.calls[0]["json"]
    assert sent["tools"] == [{"type": "function"}]
    assert sent["messages"] == [{"role": "user", "content": "q"}]
    assert sent["stream"] is False


def test_chat_step_omits_tools_when_none_are_given():
    client = _FakeOllamaClient(response_json={"message": {"content": "x"}})
    answerer = OllamaAnswerer(host="h:11434", client=client)

    answerer.chat_step([{"role": "user", "content": "q"}])

    assert "tools" not in client.calls[0]["json"]


def test_chat_step_returns_none_on_a_network_failure():
    client = _FakeOllamaClient(exception=requests.ConnectionError("down"))
    answerer = OllamaAnswerer(host="h:11434", client=client)

    assert answerer.chat_step([{"role": "user", "content": "q"}]) is None
```
Run → FAIL (`AttributeError`).

- [ ] **Step 2: Implement** — add to `OllamaAnswerer` after `answer_with_tools`:

```python
    def chat_step(self, messages: list, tools: Optional[list] = None) -> Optional[dict]:
        """One /api/chat call, returning the assistant `message` dict (which
        may carry `tool_calls`), or None on any network/parse failure. A
        building block for engines that own the loop themselves (e.g. the
        LangGraph engine in bot/analyze_graph.py); answer_with_tools is
        unchanged and keeps its own loop."""
        payload = {
            "model": self._model,
            "messages": messages,
            "stream": False,
            "options": {"num_predict": 1024},
        }
        if tools:
            payload["tools"] = tools
        try:
            response = self._client.post(
                f"http://{self._host}/api/chat", json=payload, timeout=self._timeout
            )
            response.raise_for_status()
            return response.json()["message"]
        except (requests.RequestException, KeyError, TypeError) as e:
            print(f"OllamaAnswerer call failed: {e!r}")
            return None
```
- [ ] **Step 3:** `.venv/bin/python -m pytest tests/test_rag_answer.py -v` → all PASS (existing + 3 new). Ruff clean.
- [ ] **Step 4: Commit** `feat: add OllamaAnswerer.chat_step for engines that own the loop`.

### Task A4: Engine-neutral grading module + the `/analyze` eval set

**Files:** Create `eval/analyze_eval.py`, `data/eval/analyze_set.json`, `tests/test_analyze_eval.py`, `tests/test_analyze_set.py`.

**Produces:**
- `recording_dispatch(tool_dispatch) -> (wrapped_dispatch, calls_list)`
- `grade_case(case, tool_calls, answer, fell_back) -> dict` with keys `id, tool_ok, answer_ok, fell_back, empty, passed`
- `summarize_engine(runs) -> dict` (`runs` = list of runs, each a list of result dicts that also carry `latency_s`)

- [ ] **Step 1: Failing tests** — `tests/test_analyze_eval.py`:

```python
import pytest

from eval.analyze_eval import grade_case, recording_dispatch, summarize_engine

CASE = {
    "id": "c1", "question": "q",
    "required_calls": [{"name": "get_usage_stats", "arguments": {"name": "Incineroar"}}],
    "allowed_tools": ["get_usage_stats"],
    "answer_contains_any": ["Fake Out"],
}


def test_recording_dispatch_records_calls_and_passes_results_through():
    dispatch, calls = recording_dispatch({"t": lambda args: "R"})
    assert dispatch["t"]({"a": 1}) == "R"
    assert calls == [{"name": "t", "arguments": {"a": 1}}]


def test_a_correct_run_passes():
    r = grade_case(CASE, [{"name": "get_usage_stats", "arguments": {"name": "incineroar "}}], "Its top move is Fake Out.", False)
    assert r["passed"] and r["tool_ok"] and r["answer_ok"] and not r["empty"]


def test_wrong_argument_fails_the_tool_check():
    r = grade_case(CASE, [{"name": "get_usage_stats", "arguments": {"name": "Garchomp"}}], "Fake Out", False)
    assert not r["tool_ok"] and not r["passed"]


def test_an_extra_disallowed_tool_fails_the_tool_check():
    calls = [{"name": "get_usage_stats", "arguments": {"name": "Incineroar"}}, {"name": "run_damage_calc", "arguments": {}}]
    assert not grade_case(CASE, calls, "Fake Out", False)["tool_ok"]


def test_missing_expected_text_fails_the_answer_check():
    r = grade_case(CASE, [{"name": "get_usage_stats", "arguments": {"name": "Incineroar"}}], "No idea.", False)
    assert r["tool_ok"] and not r["answer_ok"] and not r["passed"]


def test_a_fallback_never_passes_and_an_empty_answer_is_flagged():
    r = grade_case(CASE, [], "", True)
    assert r["fell_back"] and r["empty"] and not r["passed"]


def test_summarize_engine_reports_mean_std_and_latency_percentiles():
    def row(passed, latency):
        return {"passed": passed, "tool_ok": passed, "fell_back": False, "empty": False, "latency_s": latency}
    s = summarize_engine([[row(True, 1.0), row(False, 3.0)], [row(True, 2.0), row(True, 4.0)]])
    assert s["runs"] == 2 and s["cases_per_run"] == 2
    assert s["pass_rate_mean"] == pytest.approx(0.75)
    assert s["pass_rate_std"] == pytest.approx(0.3535, abs=1e-3)
    assert s["latency_p50_s"] == 3.0
    assert s["latency_p95_s"] == 4.0
```
Run → FAIL (module missing).

- [ ] **Step 2: Implement** — `eval/analyze_eval.py`:

```python
"""Engine-neutral grading for the /analyze tool-use eval (Phase 5).

Pure Python, no LangGraph import, so it runs and is unit-tested on CI's
Python 3.9. scripts/compare_analyze_engines.py supplies the live engines."""
import statistics
from typing import Callable, Dict, List, Tuple


def recording_dispatch(tool_dispatch: Dict[str, Callable[[dict], str]]) -> Tuple[dict, list]:
    """Wrap every tool so each call is appended to the returned list as
    {"name", "arguments"}; the wrapped tools behave identically."""
    calls: list = []

    def wrap(name: str, fn: Callable[[dict], str]) -> Callable[[dict], str]:
        def recorded(arguments: dict) -> str:
            calls.append({"name": name, "arguments": arguments})
            return fn(arguments)

        return recorded

    return {name: wrap(name, fn) for name, fn in tool_dispatch.items()}, calls


def _args_match(expected: dict, actual: dict) -> bool:
    return all(str(actual.get(k, "")).strip().lower() == str(v).strip().lower() for k, v in expected.items())


def grade_case(case: dict, tool_calls: List[dict], answer: str, fell_back: bool) -> dict:
    """Grade one run of one case.

    tool_ok: every required call was made (with the expected argument subset,
    case-insensitively) and no tool outside allowed_tools was called.
    answer_ok: the answer contains at least one answer_contains_any string
    (case-insensitive). passed needs both and no fallback."""
    called = {c["name"] for c in tool_calls}
    required_ok = all(
        any(c["name"] == req["name"] and _args_match(req.get("arguments", {}), c["arguments"]) for c in tool_calls)
        for req in case["required_calls"]
    )
    tool_ok = required_ok and called <= set(case["allowed_tools"])
    lowered = answer.lower()
    answer_ok = any(s.lower() in lowered for s in case["answer_contains_any"])
    return {
        "id": case["id"],
        "tool_ok": tool_ok,
        "answer_ok": answer_ok,
        "fell_back": fell_back,
        "empty": not answer.strip(),
        "passed": tool_ok and answer_ok and not fell_back,
    }


def _percentile(values: List[float], pct: float) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(pct * (len(ordered) - 1)))))
    return ordered[index]


def summarize_engine(runs: List[List[dict]]) -> dict:
    """`runs` is a list of runs, each a list of per-case result dicts (from
    grade_case plus a "latency_s" key). Returns mean +/- stdev pass rate across
    runs and pooled rates/latencies."""
    run_rates = [sum(r["passed"] for r in run) / len(run) for run in runs]
    flat = [r for run in runs for r in run]
    latencies = [r["latency_s"] for r in flat]
    n = len(flat)
    return {
        "runs": len(runs),
        "cases_per_run": len(runs[0]),
        "pass_rate_mean": statistics.mean(run_rates),
        "pass_rate_std": statistics.stdev(run_rates) if len(run_rates) > 1 else 0.0,
        "tool_ok_rate": sum(r["tool_ok"] for r in flat) / n,
        "fallback_rate": sum(r["fell_back"] for r in flat) / n,
        "empty_answer_rate": sum(r["empty"] for r in flat) / n,
        "latency_p50_s": _percentile(latencies, 0.5),
        "latency_p95_s": _percentile(latencies, 0.95),
    }
```
- [ ] **Step 3:** `.venv/bin/python -m pytest tests/test_analyze_eval.py -v` → 7 PASS (prototype-verified).

- [ ] **Step 4: Create `data/eval/analyze_set.json`** (values taken from the real data/calculator on 2026-12-03):

```json
[
  {"id": "usage-incineroar-top-move", "question": "What is Incineroar's most used move in VGC?",
   "required_calls": [{"name": "get_usage_stats", "arguments": {"name": "Incineroar"}}],
   "allowed_tools": ["get_usage_stats"], "answer_contains_any": ["Fake Out"]},
  {"id": "usage-garchomp-item", "question": "What held item does Garchomp most commonly run?",
   "required_calls": [{"name": "get_usage_stats", "arguments": {"name": "Garchomp"}}],
   "allowed_tools": ["get_usage_stats"], "answer_contains_any": ["Life Orb"]},
  {"id": "usage-kingambit-ability", "question": "What ability does Kingambit usually have?",
   "required_calls": [{"name": "get_usage_stats", "arguments": {"name": "Kingambit"}}],
   "allowed_tools": ["get_usage_stats"], "answer_contains_any": ["Defiant"]},
  {"id": "usage-sneasler-top-move", "question": "What is Sneasler's most used move?",
   "required_calls": [{"name": "get_usage_stats", "arguments": {"name": "Sneasler"}}],
   "allowed_tools": ["get_usage_stats"], "answer_contains_any": ["Close Combat"]},
  {"id": "usage-missing-rillaboom", "question": "Do you have usage stats for Rillaboom?",
   "required_calls": [{"name": "get_usage_stats", "arguments": {"name": "Rillaboom"}}],
   "allowed_tools": ["get_usage_stats"],
   "answer_contains_any": ["no usage", "not available", "don't have", "do not have", "no data", "unavailable"]},
  {"id": "calc-garchomp-eq-incineroar", "question": "How much damage does Garchomp's Earthquake do to Incineroar?",
   "required_calls": [{"name": "run_damage_calc", "arguments": {"attacker_name": "Garchomp", "defender_name": "Incineroar", "move_name": "Earthquake"}}],
   "allowed_tools": ["run_damage_calc"], "answer_contains_any": ["156-186", "91.76", "109.41"]},
  {"id": "calc-incineroar-flare-blitz-garchomp", "question": "How much does Incineroar's Flare Blitz hit Garchomp for?",
   "required_calls": [{"name": "run_damage_calc", "arguments": {"attacker_name": "Incineroar", "defender_name": "Garchomp", "move_name": "Flare Blitz"}}],
   "allowed_tools": ["run_damage_calc"], "answer_contains_any": ["40-47", "21.86", "25.68"]},
  {"id": "calc-kingambit-sucker-punch-incineroar", "question": "Calculate Kingambit's Sucker Punch into Incineroar.",
   "required_calls": [{"name": "run_damage_calc", "arguments": {"attacker_name": "Kingambit", "defender_name": "Incineroar", "move_name": "Sucker Punch"}}],
   "allowed_tools": ["run_damage_calc"], "answer_contains_any": ["28-34", "16.47", "20.0"]},
  {"id": "calc-sneasler-close-combat-kingambit", "question": "Does Sneasler's Close Combat KO Kingambit?",
   "required_calls": [{"name": "run_damage_calc", "arguments": {"attacker_name": "Sneasler", "defender_name": "Kingambit", "move_name": "Close Combat"}}],
   "allowed_tools": ["run_damage_calc"], "answer_contains_any": ["296-348", "169.14", "198.86", "KO"]},
  {"id": "no-tool-garchomp-type", "question": "What type is Garchomp?",
   "required_calls": [], "allowed_tools": [], "answer_contains_any": ["Ground"]}
]
```
- [ ] **Step 5: Failing-then-passing test that keeps the set honest** — `tests/test_analyze_set.py`:

```python
import json
from pathlib import Path

from bot.commands.calc import calc_response

ROOT = Path(__file__).resolve().parent.parent
CASES = json.loads((ROOT / "data/eval/analyze_set.json").read_text())


def test_every_case_has_the_fields_the_grader_needs():
    for case in CASES:
        assert set(case) >= {"id", "question", "required_calls", "allowed_tools", "answer_contains_any"}
    assert len({c["id"] for c in CASES}) == len(CASES)


def test_expected_damage_strings_still_match_the_real_calculator():
    records = json.loads((ROOT / "data/processed/pokemon_records.json").read_text())
    moves = json.loads((ROOT / "data/source/vgc_moves.json").read_text())["moves"]
    items = json.loads((ROOT / "data/source/vgc_items.json").read_text())
    for case in CASES:
        for call in case["required_calls"]:
            if call["name"] != "run_damage_calc":
                continue
            result = calc_response(records, moves, items=items, **call["arguments"])
            assert any(s in result for s in case["answer_contains_any"]), (case["id"], result)


def test_expected_usage_strings_still_match_the_real_usage_data():
    usage = json.loads((ROOT / "data/processed/pikalytics_usage.json").read_text())
    top = {
        "usage-incineroar-top-move": ("Incineroar", "moves"), "usage-garchomp-item": ("Garchomp", "items"),
        "usage-kingambit-ability": ("Kingambit", "abilities"), "usage-sneasler-top-move": ("Sneasler", "moves"),
    }
    for case in CASES:
        if case["id"] in top:
            species, kind = top[case["id"]]
            assert usage[species][kind][0]["name"] in case["answer_contains_any"]
    assert "Rillaboom" not in usage
```
Run: `.venv/bin/python -m pytest tests/test_analyze_set.py tests/test_analyze_eval.py -v` → PASS. (If a damage string fails, the data changed — regenerate the expected strings with the calculator; do not loosen the test.)
- [ ] **Step 6:** `ruff check .`; full suite. **Commit** `feat: engine-neutral /analyze eval grading and a 10-case tool-use set`.

### Task A5: Comparison runner + the native-engine **baseline** (live, before the graph exists)

**Files:** Create `scripts/compare_analyze_engines.py`.

- [ ] **Step 1: Write the script**

```python
"""On-demand: run the /analyze tool-use eval on one or both engines against
the live Ollama model. Not run in CI (no Ollama access).

Usage (needs LLM_HOST; the langgraph engine needs the Python >= 3.10 env):
  PYTHONPATH=. LLM_HOST=localhost:11434 LLM_TIMEOUT=90 \
    python scripts/compare_analyze_engines.py --engines native --runs 3 \
    --output data/eval/results/analyze-native.json
"""
import argparse
import json
import time
from pathlib import Path

from bot.agentic import TOOLS, build_tool_dispatch
from bot.main import _build_answerer, _load_items, _load_moves, _load_records, _load_usage
from eval.analyze_eval import grade_case, recording_dispatch, summarize_engine
from rag.answer import MALFORMED_TOOL_CALL_MESSAGE

ANALYZE_SET_PATH = Path("data/eval/analyze_set.json")


def _run_native(answerer, question, dispatch):
    answer = answerer.answer_with_tools(question, TOOLS, dispatch)
    return answer, answer == MALFORMED_TOOL_CALL_MESSAGE


def _run_langgraph(answerer, question, dispatch):
    from bot.analyze_graph import run_analyze_graph  # needs Python >= 3.10 + langgraph

    fell_back = []

    def fallback() -> str:
        fell_back.append(True)
        return ""

    answer = run_analyze_graph(answerer, question, TOOLS, dispatch, fallback)
    return answer, bool(fell_back)


ENGINES = {"native": _run_native, "langgraph": _run_langgraph}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--engines", nargs="+", choices=sorted(ENGINES), default=["native"])
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--limit", type=int, default=None, help="only the first N cases (smoke test)")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()

    cases = json.loads(ANALYZE_SET_PATH.read_text())[: args.limit]
    records, moves, items, usage = _load_records(), _load_moves(), _load_items(), _load_usage()
    answerer = _build_answerer()

    raw = {}
    for engine in args.engines:
        runs = []
        for run_index in range(args.runs):
            rows = []
            for case in cases:
                dispatch, calls = recording_dispatch(build_tool_dispatch(records, moves, items, usage, user_id=0))
                start = time.monotonic()
                answer, fell_back = ENGINES[engine](answerer, case["question"], dispatch)
                latency = time.monotonic() - start
                row = grade_case(case, calls, answer, fell_back)
                row.update({"latency_s": latency, "answer": answer, "run": run_index})
                rows.append(row)
                print(f"[{engine} run {run_index + 1}/{args.runs}] {case['id']}: "
                      f"{'PASS' if row['passed'] else 'FAIL'} ({latency:.1f}s)", flush=True)
            runs.append(rows)
        raw[engine] = {"summary": summarize_engine(runs), "runs": runs}

    for engine, data in raw.items():
        print(f"\n{engine}:")
        for key, value in data["summary"].items():
            print(f"  {key}: {value:.3f}" if isinstance(value, float) else f"  {key}: {value}")

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(raw, indent=2) + "\n")
        print(f"\nWrote {args.output}")


if __name__ == "__main__":
    main()
```
- [ ] **Step 2:** `.venv/bin/ruff check .` clean; `PYTHONPATH=. .venv/bin/python -c "import scripts.compare_analyze_engines"` imports without LangGraph (the graph import is inside `_run_langgraph`).
- [ ] **Step 3: Smoke test live** (Ollama up): `PYTHONPATH=. LLM_HOST=localhost:11434 LLM_TIMEOUT=90 .venv/bin/python scripts/compare_analyze_engines.py --engines native --runs 1 --limit 2` → two PASS/FAIL lines and a summary.
- [ ] **Step 4: Native baseline, 3 runs** (≈ 30–60 min; use `caffeinate -dims` and run from a **snapshot copy** of the repo or in a quiet tree so edits can't change code under test, as was done for the Phase 1 baseline):
  `PYTHONPATH=. LLM_HOST=localhost:11434 LLM_TIMEOUT=90 .venv/bin/python scripts/compare_analyze_engines.py --engines native --runs 3 --output data/eval/results/analyze-native.json`
  Record `pass_rate_mean ± std`, `tool_ok_rate`, `fallback_rate`, `empty_answer_rate`, p50/p95 in `RESUME.md`. This is the "before" number.
- [ ] **Step 5: Commit** `feat: on-demand /analyze engine comparison runner`.

### Task A6: The LangGraph engine

**Files:** Create `bot/analyze_graph.py`, `tests/test_analyze_graph.py`.

**Consumes:** `OllamaAnswerer.chat_step` (A3); `MALFORMED_TOOL_CALL_MESSAGE`, `OFFLINE_MESSAGE`, `TOOLS_SYSTEM_PROMPT` from `rag/answer.py`.
**Produces:** `run_analyze_graph(answerer, question, tools, tool_dispatch, fallback, history=None, max_rounds=4) -> str`; `build_analyze_graph(...)`.

Graph (mirrors the native loop; the only intentional difference is the `validate` node's empty-answer retry — Finding 4):

```
START → call_model ─(tool calls)→ run_tools ─(round cap)→ force_final ┐
           │  ▲                       │  └─(bad call)→ fallback → END  │
           │  └───────────────────────┘                               │
           └─(no tool calls)→ validate ←──────────────────────────────┘
                                 ├─(empty, retry once)→ call_model
                                 └→ END
```

- [ ] **Step 1: Failing tests** — `tests/test_analyze_graph.py` (needs the 3.11 env; skips on 3.9):

```python
import pytest

pytest.importorskip("langgraph")

from bot.analyze_graph import run_analyze_graph  # noqa: E402
from rag.answer import OFFLINE_MESSAGE  # noqa: E402

TOOLS = [{"type": "function", "function": {"name": "t", "parameters": {}}}]


class _Scripted:
    def __init__(self, replies):
        self._replies = list(replies)
        self.calls = []

    def chat_step(self, messages, tools=None):
        self.calls.append({"messages": [dict(m) for m in messages], "tools": tools})
        return self._replies.pop(0)


def _call(name="t", arguments=None):
    return {"role": "assistant", "content": "", "tool_calls": [
        {"function": {"name": name, "arguments": arguments if arguments is not None else {}}}]}


def _final(text):
    return {"role": "assistant", "content": text}


def _fb():
    return "FALLBACK"


def test_plain_answer_when_the_model_calls_no_tool():
    a = _Scripted([_final("hello")])
    assert run_analyze_graph(a, "q", TOOLS, {}, _fb) == "hello"
    assert a.calls[0]["messages"][0]["role"] == "system" and a.calls[0]["messages"][-1]["content"] == "q"


def test_tool_result_is_fed_back_then_the_final_answer_is_returned():
    a = _Scripted([_call(arguments={"x": 1}), _final("done")])
    seen = []

    def tool(args):
        seen.append(args)
        return "RESULT"

    assert run_analyze_graph(a, "q", TOOLS, {"t": tool}, _fb) == "done"
    assert seen == [{"x": 1}]
    assert a.calls[1]["messages"][-1] == {"role": "tool", "content": "RESULT"}


def test_string_arguments_are_json_decoded():
    a = _Scripted([_call(arguments='{"x": 2}'), _final("ok")])
    seen = []

    def tool(args):
        seen.append(args)
        return "r"

    run_analyze_graph(a, "q", TOOLS, {"t": tool}, _fb)
    assert seen == [{"x": 2}]


@pytest.mark.parametrize("bad", [
    {"role": "assistant", "content": "", "tool_calls": ["nope"]},
    _call(name="unknown"),
    _call(arguments="not json"),
    _call(arguments=[1, 2]),
])
def test_malformed_tool_calls_go_to_the_fallback(bad):
    a = _Scripted([bad])
    assert run_analyze_graph(a, "q", TOOLS, {"t": lambda args: "r"}, _fb) == "FALLBACK"


def test_a_tool_that_raises_value_error_goes_to_the_fallback():
    def tool(args):
        raise ValueError("bad range")  # what Phase 2's ToolArgumentError is

    a = _Scripted([_call()])
    assert run_analyze_graph(a, "q", TOOLS, {"t": tool}, _fb) == "FALLBACK"


def test_round_cap_forces_a_final_answer_without_tools():
    a = _Scripted([_call(), _call(), _final("best effort")])
    result = run_analyze_graph(a, "q", TOOLS, {"t": lambda args: "r"}, _fb, max_rounds=2)
    assert result == "best effort"
    assert a.calls[-1]["tools"] is None
    assert a.calls[-1]["messages"][-1]["role"] == "user"


def test_offline_is_returned_as_is():
    assert run_analyze_graph(_Scripted([None]), "q", TOOLS, {}, _fb) == OFFLINE_MESSAGE


def test_an_empty_answer_is_retried_once_then_accepted():
    a = _Scripted([_final(""), _final("second try")])
    assert run_analyze_graph(a, "q", TOOLS, {}, _fb) == "second try"
    assert "empty" in a.calls[1]["messages"][-1]["content"].lower()


def test_a_second_empty_answer_is_returned_not_looped():
    a = _Scripted([_final(""), _final("  ")])
    assert run_analyze_graph(a, "q", TOOLS, {}, _fb) == "  "
    assert len(a.calls) == 2


def test_history_sits_between_the_system_prompt_and_the_question():
    a = _Scripted([_final("x")])
    run_analyze_graph(a, "q", TOOLS, {}, _fb, history=[{"role": "user", "content": "earlier"}])
    assert [m["content"] for m in a.calls[0]["messages"][1:]] == ["earlier", "q"]
```
- [ ] **Step 2: Run on both interpreters, expect red/skip**
  - 3.9: `.venv/bin/python -m pytest tests/test_analyze_graph.py -v` → `1 skipped` (this is the intended CI behavior).
  - 3.11: `.venv311/bin/python -m pytest tests/test_analyze_graph.py -v` → FAIL (`bot.analyze_graph` missing).

- [ ] **Step 3: Implement** — `bot/analyze_graph.py` (prototype-verified: 13 tests pass on LangGraph 1.2.25):

```python
"""LangGraph version of the /analyze tool-calling loop (Phase 5, Option A).

Requires Python >= 3.10 (LangGraph's floor) -- NOT importable on the
project's default 3.9 environment, so nothing imports this module at
module level; bot.agentic loads it lazily behind ANALYZE_ENGINE=langgraph.

The graph mirrors OllamaAnswerer.answer_with_tools node-for-node so the two
engines can be compared fairly; the one intentional difference is `validate`,
which retries once when the model returns an empty answer (a measured
failure mode of qwen3.5:9b with default thinking)."""
import json
from typing import Callable, List, Optional, TypedDict

from langgraph.graph import END, START, StateGraph

from rag.answer import MALFORMED_TOOL_CALL_MESSAGE, OFFLINE_MESSAGE, TOOLS_SYSTEM_PROMPT

MAX_ROUNDS = 4
MAX_EMPTY_RETRIES = 1
FINAL_PROMPT = "Give your best final answer now, using the tool results above."
EMPTY_RETRY_PROMPT = "Your last reply was empty. Answer the question now, using the tool results above if any."


class AnalyzeState(TypedDict):
    messages: List[dict]
    pending_calls: List[dict]
    rounds: int
    empty_retries: int
    answer: Optional[str]


def build_analyze_graph(answerer, tools: list, tool_dispatch: dict, fallback: Callable[[], str],
                        max_rounds: int = MAX_ROUNDS):
    """`answerer` needs chat_step(messages, tools=None) -> Optional[dict];
    `fallback()` returns the plain-RAG answer used when a tool call is
    malformed (the native engine does this in bot.agentic)."""

    def call_model(state: AnalyzeState) -> dict:
        message = answerer.chat_step(state["messages"], tools=tools)
        if message is None:
            return {"answer": OFFLINE_MESSAGE}
        calls = message.get("tool_calls")
        if not calls:
            return {"answer": message.get("content", "")}
        return {
            "messages": state["messages"] + [message],
            "pending_calls": calls,
            "rounds": state["rounds"] + 1,
        }

    def run_tools(state: AnalyzeState) -> dict:
        messages = list(state["messages"])
        for call in state["pending_calls"]:
            function = call.get("function") if isinstance(call, dict) else None
            if not isinstance(function, dict):
                return {"answer": MALFORMED_TOOL_CALL_MESSAGE}
            name = function.get("name")
            arguments = function.get("arguments")
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except json.JSONDecodeError:
                    return {"answer": MALFORMED_TOOL_CALL_MESSAGE}
            if name not in tool_dispatch or not isinstance(arguments, dict):
                return {"answer": MALFORMED_TOOL_CALL_MESSAGE}
            try:
                result = tool_dispatch[name](arguments)
            except (KeyError, TypeError, ValueError):
                return {"answer": MALFORMED_TOOL_CALL_MESSAGE}
            messages.append({"role": "tool", "content": str(result)})
        return {"messages": messages, "pending_calls": []}

    def force_final(state: AnalyzeState) -> dict:
        messages = state["messages"] + [{"role": "user", "content": FINAL_PROMPT}]
        message = answerer.chat_step(messages, tools=None)
        if message is None:
            return {"answer": OFFLINE_MESSAGE}
        return {"messages": messages, "answer": message.get("content", "")}

    def validate(state: AnalyzeState) -> dict:
        if state["answer"].strip() or state["empty_retries"] >= MAX_EMPTY_RETRIES:
            return {}
        return {
            "answer": None,
            "empty_retries": state["empty_retries"] + 1,
            "messages": state["messages"] + [{"role": "user", "content": EMPTY_RETRY_PROMPT}],
        }

    def run_fallback(state: AnalyzeState) -> dict:
        return {"answer": fallback()}

    def after_model(state: AnalyzeState) -> str:
        return "validate" if state["answer"] is not None else "run_tools"

    def after_tools(state: AnalyzeState) -> str:
        if state["answer"] == MALFORMED_TOOL_CALL_MESSAGE:
            return "fallback"
        if state["rounds"] >= max_rounds:
            return "force_final"
        return "call_model"

    def after_validate(state: AnalyzeState) -> str:
        return "call_model" if state["answer"] is None else END

    graph = StateGraph(AnalyzeState)
    graph.add_node("call_model", call_model)
    graph.add_node("run_tools", run_tools)
    graph.add_node("force_final", force_final)
    graph.add_node("validate", validate)
    graph.add_node("fallback", run_fallback)
    graph.add_edge(START, "call_model")
    graph.add_conditional_edges("call_model", after_model, ["validate", "run_tools"])
    graph.add_conditional_edges("run_tools", after_tools, ["fallback", "force_final", "call_model"])
    graph.add_edge("force_final", "validate")
    graph.add_conditional_edges("validate", after_validate, ["call_model", END])
    graph.add_edge("fallback", END)
    return graph.compile()


def run_analyze_graph(answerer, question: str, tools: list, tool_dispatch: dict, fallback: Callable[[], str],
                      history: Optional[list] = None, max_rounds: int = MAX_ROUNDS) -> str:
    messages = [{"role": "system", "content": TOOLS_SYSTEM_PROMPT}]
    if history:
        messages.extend(history)
    messages.append({"role": "user", "content": question})
    graph = build_analyze_graph(answerer, tools, tool_dispatch, fallback, max_rounds)
    final = graph.invoke(
        {"messages": messages, "pending_calls": [], "rounds": 0, "empty_retries": 0, "answer": None},
        {"recursion_limit": 40},
    )
    return final["answer"]
```
(The graph is rebuilt per call — compilation is cheap and it keeps the closure over per-request `tool_dispatch`/`fallback`; caching it would need those threaded through state.)
- [ ] **Step 4:** `.venv311/bin/python -m pytest tests/test_analyze_graph.py -v` → 13 PASS; `.venv/bin/python -m pytest -q` (3.9) → graph module skipped, everything else green; `ruff check .` clean.
- [ ] **Step 5: Commit** `feat: LangGraph engine for the /analyze loop (Python >= 3.10, lazy)`.

### Task A7: Flag plumbing (`ANALYZE_ENGINE`), degrading safely

**Files:** Modify `bot/agentic.py`, `bot/main.py`, `.env.example`, `docs/DEPLOYMENT.md`; append to `tests/test_bot_agentic.py`, `tests/test_bot_main.py`.

**Produces:** `analyze_response_async(..., engine: str = "native")`; `bot.agentic._load_graph_runner()`; `bot.main._parse_analyze_engine(value) -> str`; `build_client(..., analyze_engine: str = "native")`.

- [ ] **Step 1: Failing tests** — append to `tests/test_bot_agentic.py` (reuses `_FakeAnswerer`, `_FakeIndex`, `_RECORDS`, `_MOVES`, `_ITEMS`, `_USAGE` already defined there; read the file first to match their exact call shape):

```python
def test_default_engine_is_native_and_never_touches_the_graph_loader(monkeypatch):
    def _boom():
        raise AssertionError("graph loader must not run for the native engine")

    monkeypatch.setattr("bot.agentic._load_graph_runner", _boom)

    result = asyncio.run(analyze_response_async(
        _FakeAnswerer("native answer"), "q", _RECORDS, _MOVES, _ITEMS, _USAGE, user_id=1, index=_FakeIndex()))

    assert result == "native answer"


def test_langgraph_engine_runs_the_graph_runner_with_history(monkeypatch):
    captured = {}

    def _fake_runner(answerer, question, tools, tool_dispatch, fallback, history=None):
        captured.update(question=question, history=history, tools=tools, names=set(tool_dispatch))
        return "graph answer"

    monkeypatch.setattr("bot.agentic._load_graph_runner", lambda: _fake_runner)

    result = asyncio.run(analyze_response_async(
        _FakeAnswerer("native answer"), "q", _RECORDS, _MOVES, _ITEMS, _USAGE, user_id=1,
        index=_FakeIndex(), history=[{"role": "user", "content": "earlier"}], engine="langgraph"))

    assert result == "graph answer"
    assert captured["history"] == [{"role": "user", "content": "earlier"}]
    assert captured["names"] == {"run_damage_calc", "get_stored_team", "get_usage_stats"}


def test_langgraph_engine_falls_back_to_native_when_langgraph_cannot_be_imported(monkeypatch):
    def _missing():
        raise ImportError("No module named 'langgraph'")

    monkeypatch.setattr("bot.agentic._load_graph_runner", _missing)

    result = asyncio.run(analyze_response_async(
        _FakeAnswerer("native answer"), "q", _RECORDS, _MOVES, _ITEMS, _USAGE, user_id=1,
        index=_FakeIndex(), engine="langgraph"))

    assert result == "native answer"
```
Append to `tests/test_bot_main.py`:

```python
def test_parse_analyze_engine_accepts_known_values_and_defaults_to_native():
    from bot.main import _parse_analyze_engine

    assert _parse_analyze_engine(None) == "native"
    assert _parse_analyze_engine("") == "native"
    assert _parse_analyze_engine("LangGraph") == "langgraph"
    assert _parse_analyze_engine("bogus") == "native"


def test_analyze_command_passes_engine_only_when_langgraph_is_selected(monkeypatch):
    seen = []

    async def _fake(answerer, question, records, moves, items, usage, user_id, index=None, bm25_index=None, **kwargs):
        seen.append(kwargs)
        return "ok"

    monkeypatch.setattr("bot.main.analyze_response_async", _fake)

    for engine in ("native", "langgraph"):
        _client, tree = build_client(analyze_engine=engine)
        interaction = MagicMock()
        interaction.user.id = 1
        interaction.response.defer = AsyncMock()
        interaction.followup.send = AsyncMock()
        asyncio.run(tree.get_command("analyze").callback(interaction, question="q"))

    assert seen == [{}, {"engine": "langgraph"}]
```
Run → FAIL.

- [ ] **Step 2: Implement `bot/agentic.py`** — add `ask_response` to the existing import (`from bot.commands.ask import ask_response, ask_response_async`), then:

```python
def _load_graph_runner():
    """Imported lazily: bot.analyze_graph needs LangGraph (Python >= 3.10),
    which is not installed in the default 3.9 environment."""
    from bot.analyze_graph import run_analyze_graph

    return run_analyze_graph
```
Add `engine: str = "native",` as the **last** parameter of `analyze_response_async`, and insert right after `tool_dispatch = build_tool_dispatch(...)`:

```python
    if engine == "langgraph":
        try:
            run_graph = _load_graph_runner()
        except ImportError as e:
            print(f"ANALYZE_ENGINE=langgraph unavailable ({e!r}); using the native engine")
        else:
            def fallback() -> str:
                return ask_response(
                    index, answerer, question, records=records, items=items, bm25_index=bm25_index
                )["answer"]

            return await asyncio.to_thread(
                run_graph, answerer, question, TOOLS, tool_dispatch, fallback, history=history
            )
```
(The native path below is untouched.)

- [ ] **Step 3: Implement `bot/main.py`.** Add near the other module helpers:

```python
def _parse_analyze_engine(value) -> str:
    engine = (value or "").strip().lower()
    return engine if engine in ("native", "langgraph") else "native"
```
`build_client(..., analyze_engine: str = "native")` (last parameter). Inside it, define once `engine_kwargs = {"engine": analyze_engine} if analyze_engine != "native" else {}` and add `**engine_kwargs` to **both** `analyze_response_async(...)` calls (`/analyze` and `_respond_in_channel`). In `main()`: `analyze_engine=_parse_analyze_engine(os.environ.get("ANALYZE_ENGINE")),`.
- [ ] **Step 4: Docs.** `.env.example`: document `ANALYZE_ENGINE` (`native` default; `langgraph` needs Python ≥ 3.10 + `requirements-langgraph.txt`; falls back to native with a log line if LangGraph can't be imported). `docs/DEPLOYMENT.md`: a paragraph with the server Python caveat (Task A1 Step 5), enabling = Ken installs `requirements-langgraph.txt` into the server venv, sets the var, restarts; rollback = unset + restart.
- [ ] **Step 5:** `.venv/bin/python -m pytest -q` (all green incl. every pre-existing test unchanged), `.venv311/bin/python -m pytest -q` (green, graph tests run), `ruff check .`, `check_pinned_deps.py`.
- [ ] **Step 6: Commit** `feat: ANALYZE_ENGINE flag selects the native or LangGraph /analyze engine`.

### Task A8: Optional CI workflow (Python 3.11), main CI untouched

**Files:** Create `.github/workflows/langgraph.yml`.

- [ ] **Step 1: Write it** (path-filtered so it only runs when relevant files change; main `test.yml` is **not edited**):

```yaml
name: LangGraph engine (optional)

on:
  push:
    branches: [main]
    paths: &paths
      - "bot/analyze_graph.py"
      - "bot/agentic.py"
      - "rag/answer.py"
      - "tests/test_analyze_graph.py"
      - "requirements-langgraph.txt"
      - ".github/workflows/langgraph.yml"
  pull_request:
    paths: *paths

jobs:
  graph:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.11"
          cache: pip
      - run: pip install -r requirements.txt -r requirements-langgraph.txt
      - name: Pinned-dependency comments (both files)
        run: python scripts/check_pinned_deps.py requirements-langgraph.txt
      - name: Graph tests run (not skipped) on 3.11
        run: python -m pytest tests/test_analyze_graph.py -v -rs
```
(If Task A1 Step 1 showed `requirements.txt` cannot install on 3.11, replace the install line with `pip install requests==2.32.5 pydantic==2.13.5 pytest -r requirements-langgraph.txt` **and** verify `tests/conftest.py`'s module-level imports still resolve — otherwise keep the full install.)
- [ ] **Step 2:** `python -c "import yaml,sys; yaml.safe_load(open('.github/workflows/langgraph.yml'))"` (anchors parse). Commit `ci: optional Python 3.11 job for the LangGraph engine`.
- [ ] **Step 3 (Ken, on push):** confirm the new workflow runs green on the first PR/push that touches those paths; `gh run list --workflow langgraph.yml`. A red optional job must not block the merge of unrelated work, so do **not** make it a required check.

### Task A9: Live comparison and the decision

- [ ] **Step 1:** Ollama up (`scripts/llm_toggle.sh status`), `caffeinate -dims -t 14400 &`, snapshot copy of the repo.
- [ ] **Step 2: Run both engines, 3 runs each, in the 3.11 env** (the native baseline from A5 is re-run here in the same session so both engines see the same host load):
  `PYTHONPATH=. LLM_HOST=localhost:11434 LLM_TIMEOUT=90 .venv311/bin/python scripts/compare_analyze_engines.py --engines native langgraph --runs 3 --output data/eval/results/analyze-compare.json`
  (≈ 60 calls per engine; budget 1–2 h. One engine at a time on the one Ollama host — never concurrently.)
- [ ] **Step 3: Gates** (report plainly; do not tune silently). The pass-rate comparison is **reported with std, not gated** — 10 cases × 3 runs is too small to call a winner:
  - neither engine crashes or hangs (every run produces 10 rows);
  - `langgraph` `fallback_rate` ≤ `native` `fallback_rate` + 0.05;
  - `langgraph` `latency_p50_s` ≤ 1.25 × `native`'s.
  If a gate fails, say so and do not recommend enabling the graph engine.
- [ ] **Step 4: One-line decision** for Ken, e.g. *"Native stays the default at $0 and fewest moving parts; the graph engine matches/beats it by X ± Y pass-rate points and removes Z% empty answers via the validate edge, at a latency cost of W%, but needs Python ≥ 3.10 on the server."* Include the honest caveat that the empty-answer edge is a behavior difference, so part of any gain is that edge, not the graph abstraction (and could be matched natively with a few lines or `think: false`).

### Task A10: Record, review, merge

- [ ] **Step 1:** `TAKEAWAYS.md` → "Quantifiable changes": both engines' `pass_rate_mean ± std`, `tool_ok_rate`, `fallback_rate`, `empty_answer_rate`, p50/p95, the decision line, and the Python-version finding. `ROADMAP.md`: tick the LangGraph box under Phase 5 and fill the resume bullet (add a "Phase 5" bullet with real numbers; do not invent any). `STATUS.md`: new "Shipped features" line (flag off, server Python unverified/Ken's), real test counts, refresh the `STATUS_COMMIT` marker. Server Python result from A1 Step 5 goes here.
- [ ] **Step 2:** Whole-branch review (`/code-review`), triage each finding against the code (fix real ones with a failing test first, document intended behavior, refute wrong ones), then `.venv/bin/python -m pytest -q`, `.venv311/bin/python -m pytest -q`, `ruff check .`, `check_pinned_deps.py requirements-langgraph.txt`.
- [ ] **Step 3:** Merge to `main` locally (saved preference). **Do not push or deploy.** Ken: push, then confirm the main CI is green and the optional workflow behaves; enabling on the server is a separate decision with the Python prerequisite above.

**Option A done when:** both engines have measured numbers over 3 runs in `TAKEAWAYS.md`; the deterministic parts (`eval/analyze_eval.py`, `analyze_set.json`, flag plumbing, `chat_step`) run in the main 3.9 CI and the graph tests run in the optional 3.11 job; every pre-existing test passes unchanged; the default engine is still `native`.

---

# OPTION B — Databricks Delta tables + portable SQL data-quality checks

## Option B: File Structure

| File | Action | Responsibility |
|---|---|---|
| `pipeline/export_tables.py` | Create | Flatten processed data into 7 typed CSV tables (`TABLE_COLUMNS`, `COLUMN_TYPES`) |
| `pipeline/legal_history.py` | Create | Read an old legal-Pokémon list from a git ref |
| `scripts/export_delta_tables.py` | Create | CLI: write `data/export/*.csv` |
| `databricks/sql/checks/*.sql` | Create | 8 portable pass/fail checks (rows returned = violations) |
| `databricks/sql/info/*.sql` | Create | 2 informational queries (regulation diff, usage coverage) |
| `pipeline/data_checks.py` | Create | Load CSVs into in-memory `sqlite3`, run the same `.sql` locally |
| `scripts/run_data_checks.py` | Create | CLI: print check results, exit non-zero on violations |
| `databricks/setup.sql`, `databricks/run_checks.sql`, `databricks/README.md` | Create | Human-run Databricks steps |
| `.gitignore` | Modify | `data/export/` |
| `tests/test_export_tables.py`, `tests/test_legal_history.py`, `tests/test_data_checks.py` | Create | CI tests |
| `TAKEAWAYS.md`, `ROADMAP.md`, `STATUS.md` | Modify | Numbers, ticks, state |

No `requirements.txt` change (stdlib only).

## Option B tasks

### Task B1: Verify Databricks terms and limits (human-assisted, before any code)

- [ ] **Step 1 (Ken):** Open the current Free Edition limitations page (`docs.databricks.com/aws/en/getting-started/free-edition-limitations`) and confirm each item in Finding 6 still holds — especially **non-commercial use**, **inactive-account deletion**, **restricted outbound internet**, **one 2X-Small SQL warehouse**, and that this project (a personal portfolio bot) is an acceptable use. If anything now costs money or forbids this, stop here; Option B is off.
- [ ] **Step 2 (Ken):** Create the Free Edition account/workspace himself (email OTP / Google / Microsoft sign-in). **Claude never receives credentials and never creates accounts.** Note the default **catalog name** shown in Catalog Explorer (expected `workspace`); the SQL in B6 uses that name — substitute if different.
- [ ] **Step 3:** Record the confirmed facts and the catalog name in `RESUME.md`. No commit needed unless docs change.

### Task B2: Export module (flatten processed data into typed CSV tables)

**Files:** Create `pipeline/export_tables.py`, `tests/test_export_tables.py`; modify `.gitignore`.

**Produces:** `TABLE_COLUMNS: dict`, `COLUMN_TYPES: dict`, `STAT_KEYS`, row builders, `export_all(records, usage, legal_lists, moves, items, out_dir, snapshot_label, format_code) -> dict` (table → row count).

- [ ] **Step 1: Failing tests** — `tests/test_export_tables.py`:

```python
import csv

from pipeline.export_tables import TABLE_COLUMNS, export_all

RECORDS = [{
    "name": "Garchomp", "types": ["Dragon", "Ground"],
    "base_stats": {"hp": 108, "attack": 130, "defense": 95, "sp_attack": 80, "sp_defense": 85, "speed": 102},
    "abilities": ["Sand Veil", "Rough Skin"], "learnset": ["Earthquake", "Dragon Claw"],
}, {
    "name": "Absol", "types": ["Dark"],
    "base_stats": {"hp": 65, "attack": 130, "defense": 60, "sp_attack": 75, "sp_defense": 60, "speed": 75},
    "abilities": ["Pressure"], "learnset": [],
}]
USAGE = {"Garchomp": {"moves": [{"name": "Dragon Claw", "usage_pct": 89.4}], "items": [{"name": "Life Orb", "usage_pct": 51.5}], "abilities": []}}
LEGAL = {"M-B": {"legal_pokemon": ["Garchomp"]}, "M-C": {"legal_pokemon": ["Garchomp", "Absol"]}}
MOVES = [{"name": "Earthquake", "type": "Ground", "category": "Physical", "power": 100}]
ITEMS = [{"name": "Life Orb", "description": "Boosts damage."}]


def _read(out_dir, table):
    with open(out_dir / f"{table}.csv", newline="") as f:
        return list(csv.DictReader(f))


def test_export_all_writes_every_table_with_the_declared_header(tmp_path):
    counts = export_all(RECORDS, USAGE, LEGAL, MOVES, ITEMS, tmp_path, "2026-09-04", "battledataregmbs3")

    assert set(counts) == set(TABLE_COLUMNS)
    for table, columns in TABLE_COLUMNS.items():
        with open(tmp_path / f"{table}.csv", newline="") as f:
            assert next(csv.reader(f)) == columns


def test_pokemon_rows_split_types_and_keep_base_stats(tmp_path):
    export_all(RECORDS, USAGE, LEGAL, MOVES, ITEMS, tmp_path, "s", "f")
    rows = {r["name"]: r for r in _read(tmp_path, "pokemon")}

    assert (rows["Garchomp"]["type1"], rows["Garchomp"]["type2"], rows["Garchomp"]["hp"]) == ("Dragon", "Ground", "108")
    assert rows["Absol"]["type2"] == ""


def test_child_tables_are_one_row_per_item(tmp_path):
    counts = export_all(RECORDS, USAGE, LEGAL, MOVES, ITEMS, tmp_path, "s", "f")

    assert counts["learnset"] == 2
    assert counts["pokemon_abilities"] == 3
    assert counts["pokemon_usage"] == 2
    assert counts["legal_list"] == 3


def test_usage_rows_carry_the_snapshot_label_and_format_code(tmp_path):
    export_all(RECORDS, USAGE, LEGAL, MOVES, ITEMS, tmp_path, "2026-09-04", "battledataregmbs3")
    row = _read(tmp_path, "pokemon_usage")[0]

    assert (row["snapshot_label"], row["format_code"]) == ("2026-09-04", "battledataregmbs3")
```
Run → FAIL (module missing).

- [ ] **Step 2: Implement** — `pipeline/export_tables.py` (prototype-verified against the real data: pokemon 345, learnset 23,042, pokemon_abilities 700, pokemon_usage 2,472, legal_list 660, moves 501, items 197):

```python
"""Flatten the pipeline's processed data into tidy, typed CSV tables for
loading into Delta tables on Databricks (and into sqlite3 for the CI tests of
the SQL data-quality checks). Pure stdlib."""
import csv
from pathlib import Path
from typing import Dict, List

STAT_KEYS = ["hp", "attack", "defense", "sp_attack", "sp_defense", "speed"]

TABLE_COLUMNS = {
    "pokemon": ["name", "type1", "type2"] + STAT_KEYS,
    "learnset": ["pokemon", "move"],
    "pokemon_abilities": ["pokemon", "ability"],
    "pokemon_usage": ["species", "kind", "entry_name", "usage_pct", "snapshot_label", "format_code"],
    "legal_list": ["regulation", "name"],
    "moves": ["name", "move_type", "category", "power"],
    "items": ["name", "description"],
}
USAGE_KINDS = ("moves", "items", "abilities")

# Everything not listed is TEXT. Used by the local sqlite loader so numeric
# comparisons in the SQL checks are numeric, not string comparisons. (Names
# `pokemon_usage` and `move_type` avoid Spark SQL keyword risk.)
COLUMN_TYPES = {**{k: "INTEGER" for k in STAT_KEYS}, "power": "INTEGER", "usage_pct": "REAL"}


def pokemon_rows(records: list) -> List[dict]:
    rows = []
    for r in records:
        types = list(r.get("types") or [])
        row = {"name": r["name"], "type1": types[0] if types else "", "type2": types[1] if len(types) > 1 else ""}
        for key in STAT_KEYS:
            row[key] = r.get("base_stats", {}).get(key, 0)
        rows.append(row)
    return rows


def learnset_rows(records: list) -> List[dict]:
    return [{"pokemon": r["name"], "move": m} for r in records for m in r.get("learnset", [])]


def ability_rows(records: list) -> List[dict]:
    return [{"pokemon": r["name"], "ability": a} for r in records for a in r.get("abilities", [])]


def usage_rows(usage: dict, snapshot_label: str, format_code: str) -> List[dict]:
    rows = []
    for species, entry in usage.items():
        for kind in USAGE_KINDS:
            for item in entry.get(kind, []):
                rows.append({
                    "species": species, "kind": kind, "entry_name": item["name"],
                    "usage_pct": item["usage_pct"], "snapshot_label": snapshot_label, "format_code": format_code,
                })
    return rows


def legal_rows(legal_lists: Dict[str, dict]) -> List[dict]:
    return [
        {"regulation": regulation, "name": name}
        for regulation, data in sorted(legal_lists.items())
        for name in data["legal_pokemon"]
    ]


def move_rows(moves: list) -> List[dict]:
    return [
        {"name": m["name"], "move_type": m.get("type") or "", "category": m.get("category") or "", "power": m.get("power") or 0}
        for m in moves
    ]


def item_rows(items: list) -> List[dict]:
    return [{"name": i["name"], "description": i.get("description", "")} for i in items]


def write_csv(path: Path, columns: List[str], rows: List[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def export_all(records, usage, legal_lists, moves, items, out_dir, snapshot_label, format_code) -> Dict[str, int]:
    out_dir = Path(out_dir)
    tables = {
        "pokemon": pokemon_rows(records),
        "learnset": learnset_rows(records),
        "pokemon_abilities": ability_rows(records),
        "pokemon_usage": usage_rows(usage, snapshot_label, format_code),
        "legal_list": legal_rows(legal_lists),
        "moves": move_rows(moves),
        "items": item_rows(items),
    }
    for name, rows in tables.items():
        write_csv(out_dir / f"{name}.csv", TABLE_COLUMNS[name], rows)
    return {name: len(rows) for name, rows in tables.items()}
```
- [ ] **Step 3:** `.gitignore` += `data/export/`. Run tests → 4 PASS; `ruff check .` clean. **Commit** `feat: export processed data as typed CSV tables for Delta/SQL checks`.

### Task B3: Legal-list history from git + the export CLI

**Files:** Create `pipeline/legal_history.py`, `scripts/export_delta_tables.py`, `tests/test_legal_history.py`.

**Produces:** `load_legal_from_git(repo_dir, ref, path) -> dict` (parsed JSON of that file at that ref).

- [ ] **Step 1: Failing test** — `tests/test_legal_history.py` (builds a throwaway git repo; no network):

```python
import json
import subprocess

import pytest

from pipeline.legal_history import load_legal_from_git


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def test_reads_an_old_version_of_a_file_from_a_git_ref(tmp_path):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "t")
    path = tmp_path / "legal.json"
    path.write_text(json.dumps({"regulation": "M-B", "legal_pokemon": ["A"]}))
    _git(tmp_path, "add", "legal.json")
    _git(tmp_path, "commit", "-q", "-m", "first")
    path.write_text(json.dumps({"regulation": "M-C", "legal_pokemon": ["A", "B"]}))
    _git(tmp_path, "commit", "-q", "-am", "second")

    old = load_legal_from_git(tmp_path, "HEAD~1", "legal.json")

    assert old["regulation"] == "M-B" and old["legal_pokemon"] == ["A"]


def test_a_missing_ref_or_path_raises_a_clear_error(tmp_path):
    _git(tmp_path, "init", "-q")
    with pytest.raises(RuntimeError, match="could not read"):
        load_legal_from_git(tmp_path, "HEAD", "nope.json")
```
- [ ] **Step 2: Implement** — `pipeline/legal_history.py`:

```python
import json
import subprocess
from pathlib import Path


def load_legal_from_git(repo_dir, ref: str, path: str) -> dict:
    """Parsed JSON of `path` as it was at git `ref` (e.g. the retired M-B
    legal list, which the M-C rollout deleted from the working tree)."""
    result = subprocess.run(
        ["git", "-C", str(Path(repo_dir)), "show", f"{ref}:{path}"],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"could not read {path} at {ref}: {result.stderr.strip()}")
    return json.loads(result.stdout)
```
- [ ] **Step 3: CLI** — `scripts/export_delta_tables.py`:

```python
"""Write the typed CSV tables used for Databricks and the local SQL checks.

Usage: PYTHONPATH=. python scripts/export_delta_tables.py \
         --snapshot-label 2026-09-04 --format-code battledataregmbs3 \
         --extra-legal M-B=5545e28^:data/source/legal_pokemon_m-b.json
(5545e28 is the commit that deleted the M-B list; its parent has it.)"""
import argparse
import json
from pathlib import Path

from pipeline.export_tables import export_all
from pipeline.legal_history import load_legal_from_git

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", type=Path, default=ROOT / "data/export")
    parser.add_argument("--snapshot-label", required=True)
    parser.add_argument("--format-code", required=True)
    parser.add_argument("--extra-legal", action="append", default=[], metavar="REG=REF:PATH")
    args = parser.parse_args()

    def load(rel: str):
        return json.loads((ROOT / rel).read_text())

    current = load("data/source/legal_pokemon_m-c.json")
    legal_lists = {current["regulation"]: current}
    for spec in args.extra_legal:
        regulation, _, ref_path = spec.partition("=")
        ref, _, path = ref_path.partition(":")
        legal_lists[regulation] = load_legal_from_git(ROOT, ref, path)

    counts = export_all(
        load("data/processed/pokemon_records.json"), load("data/processed/pikalytics_usage.json"),
        legal_lists, load("data/source/vgc_moves.json")["moves"], load("data/source/vgc_items.json"),
        args.out_dir, args.snapshot_label, args.format_code,
    )
    for table, n in counts.items():
        print(f"{table}: {n} rows")


if __name__ == "__main__":
    main()
```
(Hard-coding the M-C file name mirrors `bot/main.py`'s `data/source` constants; `find_legal_pokemon_file` in `pipeline/build_records.py` can replace it when the next regulation ships.)
- [ ] **Step 4:** run tests → PASS; run the CLI: `PYTHONPATH=. .venv/bin/python scripts/export_delta_tables.py --snapshot-label 2026-09-04 --format-code battledataregmbs3 --extra-legal 'M-B=5545e28^:data/source/legal_pokemon_m-b.json'` → expect `pokemon: 345`, `learnset: 23042`, `pokemon_abilities: 700`, `pokemon_usage: 2472`, `legal_list: 660`, `moves: 501`, `items: 197`. **Commit** `feat: export CLI with legal-list history recovered from git`.

### Task B4: The portable SQL checks, their local runner, and CI tests

**Files:** Create `databricks/sql/checks/*.sql` (8), `databricks/sql/info/*.sql` (2), `pipeline/data_checks.py`, `scripts/run_data_checks.py`, `tests/test_data_checks.py`.

**Dialect rule (put it in every reviewer's head):** the files use only constructs that mean the same in SQLite and Spark SQL — `SELECT`, `NOT EXISTS`, `GROUP BY`/`HAVING`, `UNION ALL`, `LEFT JOIN`, `COUNT/SUM/MAX`, `IN`, `DISTINCT`. No dialect functions, no correlated subqueries inside aggregates (a first draft of `usage_coverage` used one; it was rewritten as a `LEFT JOIN`). Unqualified table names; Databricks runs `USE` first (B6).

- [ ] **Step 1: Create the 8 check files** — each returns **violating rows** (empty = pass).

`databricks/sql/checks/records_match_legal_list.sql`
```sql
SELECT 'missing_from_pokemon' AS problem, l.name AS detail
FROM legal_list l
WHERE l.regulation = (SELECT MAX(regulation) FROM legal_list)
  AND NOT EXISTS (SELECT 1 FROM pokemon p WHERE p.name = l.name)
UNION ALL
SELECT 'not_in_legal_list' AS problem, p.name AS detail
FROM pokemon p
WHERE NOT EXISTS (
  SELECT 1 FROM legal_list l
  WHERE l.regulation = (SELECT MAX(regulation) FROM legal_list) AND l.name = p.name
)
```
`usage_species_exist.sql`
```sql
SELECT DISTINCT u.species AS detail
FROM pokemon_usage u
WHERE NOT EXISTS (SELECT 1 FROM pokemon p WHERE p.name = u.species)
```
`usage_pct_in_range.sql`
```sql
SELECT species, kind, entry_name, usage_pct
FROM pokemon_usage
WHERE usage_pct < 0 OR usage_pct > 100
```
`usage_share_sums.sql`
```sql
SELECT species, kind, SUM(usage_pct) AS total
FROM pokemon_usage
WHERE kind IN ('items', 'abilities')
GROUP BY species, kind
HAVING SUM(usage_pct) > 100.5
```
`pokemon_unique_names.sql`
```sql
SELECT name, COUNT(*) AS copies
FROM pokemon
GROUP BY name
HAVING COUNT(*) > 1
```
`pokemon_base_stats_positive.sql`
```sql
SELECT name
FROM pokemon
WHERE hp <= 0 OR attack <= 0 OR defense <= 0 OR sp_attack <= 0 OR sp_defense <= 0 OR speed <= 0
```
`learnset_moves_exist.sql`
```sql
SELECT DISTINCT l.move AS detail
FROM learnset l
WHERE NOT EXISTS (SELECT 1 FROM moves m WHERE m.name = l.move)
```
`pokemon_have_abilities.sql`
```sql
SELECT p.name
FROM pokemon p
WHERE NOT EXISTS (SELECT 1 FROM pokemon_abilities a WHERE a.pokemon = p.name)
```
- [ ] **Step 2: Create the 2 informational queries**

`databricks/sql/info/regulation_diff.sql` (edit the two labels when a new regulation ships)
```sql
SELECT 'added_in_M-C' AS change, n.name
FROM legal_list n
WHERE n.regulation = 'M-C'
  AND NOT EXISTS (SELECT 1 FROM legal_list o WHERE o.regulation = 'M-B' AND o.name = n.name)
UNION ALL
SELECT 'removed_in_M-C' AS change, o.name
FROM legal_list o
WHERE o.regulation = 'M-B'
  AND NOT EXISTS (SELECT 1 FROM legal_list n WHERE n.regulation = 'M-C' AND n.name = o.name)
```
`databricks/sql/info/usage_coverage.sql`
```sql
SELECT l.regulation,
       COUNT(*) AS legal_species,
       COUNT(u.species) AS with_usage
FROM legal_list l
LEFT JOIN (SELECT DISTINCT species FROM pokemon_usage) u ON u.species = l.name
GROUP BY l.regulation
ORDER BY l.regulation
```
- [ ] **Step 3: Failing tests** — `tests/test_data_checks.py` (a seeded violation per check, a clean fixture, the two info queries, and the real-data expectations):

```python
import json
from pathlib import Path

import pytest

from pipeline.data_checks import load_tables, run_all, run_check
from pipeline.export_tables import export_all

ROOT = Path(__file__).resolve().parent.parent
CHECKS = ROOT / "databricks/sql/checks"
INFO = ROOT / "databricks/sql/info"


def _rec(name, abilities=("A",), hp=50):
    return {"name": name, "types": ["Fire"],
            "base_stats": {"hp": hp, "attack": 1, "defense": 1, "sp_attack": 1, "sp_defense": 1, "speed": 1},
            "abilities": list(abilities), "learnset": ["Tackle"]}


def _export(tmp_path, records, usage, legal, moves=None, items=None):
    moves = moves if moves is not None else [{"name": "Tackle", "type": "Normal", "category": "Physical", "power": 40}]
    export_all(records, usage, legal, moves, items or [], tmp_path, "snap", "fmt")
    return load_tables(tmp_path)


GOOD_LEGAL = {"M-C": {"legal_pokemon": ["A", "B"]}}
GOOD_USAGE = {"A": {"moves": [{"name": "Tackle", "usage_pct": 90.0}],
                    "items": [{"name": "Sash", "usage_pct": 60.0}],
                    "abilities": [{"name": "A", "usage_pct": 100.0}]}}


def test_clean_fixture_passes_every_check(tmp_path):
    conn = _export(tmp_path, [_rec("A"), _rec("B")], GOOD_USAGE, GOOD_LEGAL)
    assert {k: v for k, v in run_all(conn, CHECKS).items() if v} == {}


@pytest.mark.parametrize("check,records,usage,legal,moves", [
    ("records_match_legal_list", [_rec("A")], GOOD_USAGE, GOOD_LEGAL, None),
    ("records_match_legal_list", [_rec("A"), _rec("B"), _rec("Z")], GOOD_USAGE, GOOD_LEGAL, None),
    ("usage_species_exist", [_rec("A"), _rec("B")], {"Ghost": GOOD_USAGE["A"]}, GOOD_LEGAL, None),
    ("usage_pct_in_range", [_rec("A"), _rec("B")],
     {"A": {"moves": [{"name": "Tackle", "usage_pct": 120.0}], "items": [], "abilities": []}}, GOOD_LEGAL, None),
    ("usage_share_sums", [_rec("A"), _rec("B")],
     {"A": {"moves": [], "items": [{"name": "x", "usage_pct": 70.0}, {"name": "y", "usage_pct": 40.0}], "abilities": []}},
     GOOD_LEGAL, None),
    ("pokemon_unique_names", [_rec("A"), _rec("A"), _rec("B")], GOOD_USAGE, GOOD_LEGAL, None),
    ("pokemon_base_stats_positive", [_rec("A", hp=0), _rec("B")], GOOD_USAGE, GOOD_LEGAL, None),
    ("learnset_moves_exist", [_rec("A"), _rec("B")], GOOD_USAGE, GOOD_LEGAL,
     [{"name": "Other", "move_type": "x", "category": "y", "power": 1}]),
    ("pokemon_have_abilities", [_rec("A", abilities=()), _rec("B")], GOOD_USAGE, GOOD_LEGAL, None),
])
def test_each_check_catches_its_seeded_violation(tmp_path, check, records, usage, legal, moves):
    conn = _export(tmp_path, records, usage, legal, moves)
    assert run_check(conn, CHECKS / f"{check}.sql") != []


def test_regulation_diff_lists_added_and_removed_species(tmp_path):
    legal = {"M-B": {"legal_pokemon": ["A", "Old"]}, "M-C": {"legal_pokemon": ["A", "New"]}}
    conn = _export(tmp_path, [_rec("A"), _rec("New")], GOOD_USAGE, legal)
    assert sorted(run_check(conn, INFO / "regulation_diff.sql")) == [("added_in_M-C", "New"), ("removed_in_M-C", "Old")]


def test_usage_coverage_counts_legal_species_with_usage_per_regulation(tmp_path):
    legal = {"M-B": {"legal_pokemon": ["A", "B"]}, "M-C": {"legal_pokemon": ["A", "B", "C"]}}
    conn = _export(tmp_path, [_rec("A"), _rec("B"), _rec("C")], GOOD_USAGE, legal)
    assert run_check(conn, INFO / "usage_coverage.sql") == [("M-B", 2, 1), ("M-C", 3, 1)]


def test_real_data_has_only_the_known_findings(tmp_path):
    """Pins today's real result so a data regression OR an accidental fix is
    noticed. The 3 species below have no abilities in pokemon_records.json
    (root cause not investigated -- see Findings, item 8)."""
    records = json.loads((ROOT / "data/processed/pokemon_records.json").read_text())
    usage = json.loads((ROOT / "data/processed/pikalytics_usage.json").read_text())
    legal = {"M-C": json.loads((ROOT / "data/source/legal_pokemon_m-c.json").read_text())}
    moves = json.loads((ROOT / "data/source/vgc_moves.json").read_text())["moves"]
    items = json.loads((ROOT / "data/source/vgc_items.json").read_text())
    conn = _export(tmp_path, records, usage, legal, moves, items)

    failing = {k: sorted(v) for k, v in run_all(conn, CHECKS).items() if v}

    assert failing == {"pokemon_have_abilities": [("Golisopod",), ("Mega Baxcalibur",), ("Mega Golisopod",)]}
```
Run → FAIL (`pipeline.data_checks` missing).

- [ ] **Step 4: Implement** — `pipeline/data_checks.py`:

```python
"""Run the portable SQL data-quality checks locally against the exported CSV
tables using stdlib sqlite3. The SAME .sql files run on Databricks (Spark
SQL), so CI gets deterministic coverage of the logic Ken runs in the cloud.

Dialect rule for every file in databricks/sql/: only constructs that mean the
same in SQLite and Spark SQL (NOT EXISTS, GROUP BY/HAVING, UNION ALL, LEFT
JOIN, SUM/COUNT/MAX, IN). No dialect-specific functions."""
import csv
import sqlite3
from pathlib import Path
from typing import Dict, List

from pipeline.export_tables import COLUMN_TYPES, TABLE_COLUMNS


def load_tables(csv_dir) -> sqlite3.Connection:
    csv_dir = Path(csv_dir)
    conn = sqlite3.connect(":memory:")
    for table, columns in TABLE_COLUMNS.items():
        decl = ", ".join(f"{c} {COLUMN_TYPES.get(c, 'TEXT')}" for c in columns)
        conn.execute(f"CREATE TABLE {table} ({decl})")
        with open(csv_dir / f"{table}.csv", newline="") as f:
            rows = [[row[c] for c in columns] for row in csv.DictReader(f)]
        conn.executemany(f"INSERT INTO {table} VALUES ({', '.join('?' * len(columns))})", rows)
    return conn


def run_check(conn: sqlite3.Connection, sql_path) -> List[tuple]:
    """Rows returned = violations; an empty list means the check passed."""
    return conn.execute(Path(sql_path).read_text()).fetchall()


def run_all(conn: sqlite3.Connection, sql_dir) -> Dict[str, List[tuple]]:
    return {p.stem: run_check(conn, p) for p in sorted(Path(sql_dir).glob("*.sql"))}
```
- [ ] **Step 5: Runner CLI** — `scripts/run_data_checks.py`:

```python
"""Run the portable data-quality checks against data/export/*.csv.
Exit code 1 if any check returns violations.
Usage: PYTHONPATH=. python scripts/run_data_checks.py [--csv-dir data/export]"""
import argparse
import sys
from pathlib import Path

from pipeline.data_checks import load_tables, run_all, run_check

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv-dir", type=Path, default=ROOT / "data/export")
    args = parser.parse_args()

    conn = load_tables(args.csv_dir)
    results = run_all(conn, ROOT / "databricks/sql/checks")
    for name, rows in results.items():
        print(f"{'PASS' if not rows else 'FAIL'} {name}: {len(rows)} violation(s)")
        for row in rows[:10]:
            print(f"    {row}")
    print("\ninfo:")
    for path in sorted((ROOT / "databricks/sql/info").glob("*.sql")):
        rows = run_check(conn, path)
        print(f"  {path.stem}: {len(rows)} row(s); first: {rows[:3]}")
    return 1 if any(results.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
```
- [ ] **Step 6:** `.venv/bin/python -m pytest tests/test_data_checks.py -v` → 13 PASS (prototype-verified; the real-data test pins the 3 known findings); `ruff check .`; run the CLI after exporting — expect 7 PASS and 1 FAIL (`pokemon_have_abilities: 3`), exit code 1, info lines `usage_coverage: 2 row(s); first: [('M-B', 315, 208), ('M-C', 345, 208)]` and `regulation_diff: 30 row(s)`. **Commit** `feat: portable SQL data-quality checks with local sqlite runner and CI tests`.
- [ ] **Step 7 (decide with Ken, not silently):** the 3 findings are real data gaps. Out of scope to fix here (Phase 5 is a measurement/portfolio phase) — record them in `STATUS.md` "What's left" as a follow-up (`pipeline/build_records.py` ability-slug mapping for Golisopod/Baxcalibur forms). If Ken wants them fixed, that is a separate TDD change with its own tests.

### Task B5: Databricks scripts (written by Claude, run by Ken)

**Files:** Create `databricks/setup.sql`, `databricks/run_checks.sql`, `databricks/README.md`.

- [ ] **Step 1: `databricks/setup.sql`** — run cell by cell in a Databricks SQL editor/notebook. **Verify the catalog name from B1 Step 2** (`workspace` assumed) and that `read_files` is available in the workspace (current Databricks SQL function; if not, the `spark.read.csv` fallback is in the README):

```sql
-- 1. Schema and landing volume (idempotent)
CREATE SCHEMA IF NOT EXISTS workspace.pikarag;
CREATE VOLUME IF NOT EXISTS workspace.pikarag.landing;
-- 2. (human) Upload the 7 CSVs from data/export/ into
--    /Volumes/workspace/pikarag/landing/  via Catalog -> workspace -> pikarag
--    -> landing -> "Upload to this volume".  (UI upload: no token needed.)
USE CATALOG workspace;
USE SCHEMA pikarag;

-- 3. Delta tables (managed). Types are cast explicitly so the checks compare numbers.
CREATE OR REPLACE TABLE pokemon AS
SELECT name, type1, type2, CAST(hp AS INT) AS hp, CAST(attack AS INT) AS attack, CAST(defense AS INT) AS defense,
       CAST(sp_attack AS INT) AS sp_attack, CAST(sp_defense AS INT) AS sp_defense, CAST(speed AS INT) AS speed
FROM read_files('/Volumes/workspace/pikarag/landing/pokemon.csv', format => 'csv', header => true);

CREATE OR REPLACE TABLE learnset AS
SELECT pokemon, move FROM read_files('/Volumes/workspace/pikarag/landing/learnset.csv', format => 'csv', header => true);

CREATE OR REPLACE TABLE pokemon_abilities AS
SELECT pokemon, ability FROM read_files('/Volumes/workspace/pikarag/landing/pokemon_abilities.csv', format => 'csv', header => true);

CREATE OR REPLACE TABLE pokemon_usage AS
SELECT species, kind, entry_name, CAST(usage_pct AS DOUBLE) AS usage_pct, snapshot_label, format_code
FROM read_files('/Volumes/workspace/pikarag/landing/pokemon_usage.csv', format => 'csv', header => true);

CREATE OR REPLACE TABLE legal_list AS
SELECT regulation, name FROM read_files('/Volumes/workspace/pikarag/landing/legal_list.csv', format => 'csv', header => true);

CREATE OR REPLACE TABLE moves AS
SELECT name, move_type, category, CAST(power AS INT) AS power
FROM read_files('/Volumes/workspace/pikarag/landing/moves.csv', format => 'csv', header => true);

CREATE OR REPLACE TABLE items AS
SELECT name, description FROM read_files('/Volumes/workspace/pikarag/landing/items.csv', format => 'csv', header => true);

-- 4. Row counts to compare with the local export (Task B3 Step 4).
SELECT 'pokemon' AS t, COUNT(*) AS n FROM pokemon UNION ALL SELECT 'learnset', COUNT(*) FROM learnset
UNION ALL SELECT 'pokemon_abilities', COUNT(*) FROM pokemon_abilities UNION ALL SELECT 'pokemon_usage', COUNT(*) FROM pokemon_usage
UNION ALL SELECT 'legal_list', COUNT(*) FROM legal_list UNION ALL SELECT 'moves', COUNT(*) FROM moves
UNION ALL SELECT 'items', COUNT(*) FROM items;
```
- [ ] **Step 2: `databricks/run_checks.sql`** — a header comment plus, for each file in `databricks/sql/checks/`, the file's SQL pasted under a `-- check: <name>` comment (generate it with a one-liner so it can't drift: `for f in databricks/sql/checks/*.sql; do printf -- '-- check: %s\n' "$(basename "$f" .sql)"; cat "$f"; printf ';\n\n'; done > databricks/run_checks.sql`, then prepend `USE CATALOG workspace; USE SCHEMA pikarag;`), then the two `info/` queries the same way. Commit the generated file; regenerate when a check changes. Add a test to `tests/test_data_checks.py`:

```python
def test_run_checks_sql_contains_every_check_file():
    combined = (ROOT / "databricks/run_checks.sql").read_text()
    for path in sorted(CHECKS.glob("*.sql")) + sorted(INFO.glob("*.sql")):
        assert path.read_text().strip() in combined, path.name
```
- [ ] **Step 3: `databricks/README.md`** — the exact human-run sequence: (1) locally `PYTHONPATH=. .venv/bin/python scripts/export_delta_tables.py …` (command from B3); (2) UI-upload the 7 CSVs to the volume (no token); (3) run `setup.sql` cell by cell; (4) run `run_checks.sql`; (5) paste results back to Claude. Include the `spark.read.csv` fallback if `read_files` is unavailable, and a note that **a token-based upload (Databricks SDK/CLI) is deliberately not used** — it would put a credential in play. State the Free-Edition caveats from B1.
- [ ] **Step 4:** run the new test → PASS; `ruff check .`. **Commit** `docs: Databricks setup and check scripts (human-run)`.

### Task B6: Run on Databricks and record (Ken-executed)

- [ ] **Step 1 (Ken):** follow `databricks/README.md`. Expected, if Spark SQL agrees with SQLite: row counts `pokemon 345, learnset 23042, pokemon_abilities 700, pokemon_usage 2472, legal_list 660, moves 501, items 197`; 7 checks return 0 rows; `pokemon_have_abilities` returns the 3 species; `regulation_diff` returns 30 rows all `added_in_M-C`; `usage_coverage` returns `M-B 315/208`, `M-C 345/208`.
- [ ] **Step 2 (Ken → Claude):** paste the outputs. **Any difference from the local run is a dialect finding** — fix the `.sql` file so it still passes the local tests *and* gives the Databricks result, then regenerate `run_checks.sql`, re-run the test, commit as `fix: make <check> portable to Spark SQL`. Do not special-case Databricks.
- [ ] **Step 3:** If Free Edition quota or the terms (B1) block a step, record that as the outcome rather than working around it.

### Task B7: Record, review, merge

- [ ] **Step 1:** `TAKEAWAYS.md`: 8 portable checks / 7 clean / 3 real findings (named), regulation diff +30/−0 (315 → 345), usage coverage 66.0% (M-B) vs 60.3% (M-C), row counts, and "verified identical on SQLite (CI) and Spark SQL (Databricks Free Edition)" **only if B6 confirmed it**. Say plainly that there is **one** usage snapshot, so no trend is claimed (Finding 7). `ROADMAP.md`: tick the Databricks box and adjust its wording to what was actually built (the "usage trend" clause becomes "usage coverage per regulation"); add a Phase 5 resume bullet using only measured numbers. `STATUS.md`: feature line, the 3 findings as follow-ups, real test count, marker.
- [ ] **Step 2:** `/code-review` the branch; triage each finding against the code; `.venv/bin/python -m pytest -q`, `ruff check .`, `check_pinned_deps.py`.
- [ ] **Step 3:** Merge to `main` locally. **Do not push** without Ken's go-ahead.

**Option B done when:** the export and all checks run in CI (SQLite) with a seeded-violation test per check; the same SQL ran on Databricks and Ken confirmed the results (or the blocker is documented); the numbers are in `TAKEAWAYS.md`; no new Python dependency was added; every pre-existing test passes unchanged.

---

## Self-review (checked against `ROADMAP.md` Phase 5 and the user's brief)

**Coverage**
- *LangGraph option* ("reimplement `/analyze`'s loop as a LangGraph graph (retrieve → tool call → answer → validate, with retry edges) behind a flag; run the same evals on both; write up the trade-off"): graph with call/tools/force-final/validate/fallback nodes and retry edges (A6), behind `ANALYZE_ENGINE` (A7), same eval set on both engines with variance (A4, A5, A9), trade-off in `TAKEAWAYS.md` (A10). The "retrieve" stage appears as the plain-RAG `fallback` node, matching where the native engine uses retrieval today — noted, not invented as a new always-on step. ✔
- *Databricks option* ("load `pipeline/` output into Delta tables on the free tier (check current terms first); Spark SQL data-quality checks e.g. every indexed Pokémon exists in the legal-list table; usage-trend query across regulation changes"): terms check first (B1), export + Delta tables (B2, B5), legal-list check (`records_match_legal_list`), more checks (B4), and the trend clause **deliberately narrowed** to regulation-diff + usage-coverage because only one usage snapshot exists (Finding 7). ✔ (deviation flagged, not hidden)
- *Python 3.9 CI constraint:* handled as a first-class finding with a separate requirements file, lazy import, skip-on-3.9 tests, an optional 3.11 workflow, an exact pin, and a graceful runtime fallback (Findings 1, A1, A2, A6–A8). Main CI untouched. ✔
- *$0 priority:* both options $0; B's Free-Edition limits and non-commercial restriction are stated, not glossed. ✔
- *Human-only steps:* account creation, uploads, running Databricks SQL, tokens (explicitly avoided), server Python check, deploys, flags — all handed to Ken with commands. ✔

**Placeholder scan:** no TBD/TODO; every code step carries code. Items that genuinely cannot be known now are explicit **verification steps with stop conditions** (3.11 install of `requirements.txt` in A1, server Python in A1, catalog name and `read_files` in B1/B5, Spark-vs-SQLite agreement in B6) — not placeholders. One real-data expectation (the 3 findings) is pinned in a test and labelled as today's result.

**Type/name consistency:** `chat_step(messages, tools=None) -> Optional[dict]` is the same in A3, the graph (A6) and the test fakes; `run_analyze_graph(answerer, question, tools, tool_dispatch, fallback, history=None, max_rounds=4)` matches `_load_graph_runner` usage in A7 and `compare_analyze_engines.py` in A5; `grade_case(case, tool_calls, answer, fell_back)` and `summarize_engine(runs)` match across A4/A5; the set's keys (`required_calls`, `allowed_tools`, `answer_contains_any`) match `grade_case`; Option B's table/column names (`pokemon_usage`, `move_type`, `pokemon_abilities`) are identical in `TABLE_COLUMNS`, the SQL files, `setup.sql` and the tests; `COLUMN_TYPES` is the single source for the sqlite typing.

**What was actually verified while writing this plan (scratch prototypes, repo untouched):** LangGraph 1.2.25 installs on Python 3.11 with `Requires-Python >=3.10`; the graph module's 13 tests pass there and the module skips cleanly on 3.9; the eval-grading module's 7 tests pass on 3.9; the SQL checks' 13 tests pass on SQLite against real data with the exact results quoted above; all prototype code is ruff-clean under `E4,E7,E9,F` (after removing two unused imports, already reflected here). **Not verified:** anything on Databricks itself, the Oracle server's Python version, installing `requirements.txt` on Python 3.11, and any live-model behavior of the graph.

**Open risks to watch while executing:** (1) Option A — a 10-case set makes pass-rate differences noisy; the plan reports std and gates only on crashes/fallback/latency. (2) Option A — `requirements.txt` (torch pin) may not install on 3.11, which changes the optional CI job (A1 Step 1 / A8). (3) Option A — the validate-edge is a behavior difference; any gain must be attributed to it honestly. (4) Option B — Spark SQL dialect drift or Free-Edition quota/terms changes can block the Databricks run; the local SQLite coverage still stands on its own. (5) Both — Phases 2/3 edit `scripts/run_eval.py`; this plan avoids it, so a merge conflict there is not caused by Phase 5.
