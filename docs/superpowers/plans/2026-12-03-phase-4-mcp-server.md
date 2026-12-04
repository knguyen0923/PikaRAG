# Phase 4 — Read-only MCP Server Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Expose PikaRAG's retrieval, Pikalytics usage stats and deterministic damage calculator as three read-only MCP tools (`search_pokemon_data`, `get_usage_stats`, `calc_damage`) that Claude Code / Claude Desktop can call over stdio, sharing `/analyze`'s tool implementations and guardrail layer.

**Architecture:** A new top-level package `mcp_server/` (not under `bot/`, so it never needs a Discord client) with four small modules: `context.py` (repo-anchored data loading), `search.py` (a lazy, thread-safe wrapper around the existing hybrid retriever), `tools.py` (the three tool functions, calling `bot.agentic.build_tool_dispatch` and Phase 2's `validate_tool_arguments`), and `server.py` (registers them on an `MCPServer`). Because the `mcp` SDK needs Python ≥ 3.10 and the project/CI is pinned to 3.9, the server runs in its **own venv (`.venv-mcp`, Python 3.11) with its own requirements file and its own CI job**; the main 3.9 job and `requirements.txt` are untouched. No tool needs an LLM, so none of it needs Ollama.

**Tech Stack:** `mcp==2.3.0` (official Python SDK, 2.x API: `MCPServer`, `mcp.Client`, `ToolError`), Python 3.11 for the MCP env, existing Chroma / sentence-transformers / rank_bm25 stack, pytest, ruff.

**Spec:** `ROADMAP.md` (Phase 4 section). Per the same convention as `PHASEPLAN.md`, this file is the combined design + implementation plan; no separate spec doc.

## Global Constraints

Copied from `ROADMAP.md`, plus constraints found while reading the code:

- Production stays as is: `/ask` and `/analyze` keep self-hosted Ollama `qwen3.5:9b` at $0/query. **The MCP server is local-only and is never deployed to Oracle.**
- Purely additive. Every existing test passes **unchanged**. New tests are added in new files, never edited into old ones. Only two existing files are modified: `.github/workflows/test.yml` (new job added) and `scripts/check_pinned_deps.py` (also checks the new requirements file); plus `.gitignore` and `README.md`.
- Every new dependency is `==`-pinned with a comment on the line directly above (`scripts/check_pinned_deps.py` enforces this — Task 1 extends it to cover `requirements-mcp.txt`, which it would otherwise silently skip because the path is hard-coded).
- **Read-only tools only.** No tool writes anything. `get_stored_team` is **not** exposed (it is bound to a Discord user id an MCP client doesn't have, and reads user data). No secrets, no owner-only data, no `.env` access.
- **No tool may require an LLM or network.** CI cannot reach Ollama; MCP tools are pure data/retrieval/calculation.
- **Stdout belongs to the protocol.** On the stdio transport nothing in the server process may `print()` to stdout (logs go to stderr).
- **CI runs Python 3.9 for the main job.** New files must still parse on 3.9 (no `X | None`, no `match`, no `list[str]` in annotations evaluated at runtime): `ruff check .` in the 3.9 job lints `mcp_server/` and `tests_mcp/` too. `mcp` itself is only imported by code that runs in the 3.11 job.
- Ruff rules are `E4, E7, E9, F`: no unused imports, no bare `except:`, imports at top of file (that is why new test code goes in new files, not appended to old ones that have mid-file imports).
- **Human-only actions (Ken):** registering the server in Claude Code / Claude Desktop config (it edits his tool configuration), and running any deploy. Claude may create the local `.venv-mcp` and run the server/tests locally, but hands Ken exact commands for registration. Claude never touches AWS/secrets/production for this phase.
- **Depends on Phase 2.** This plan consumes `bot/tool_guard.py` (`ToolArgumentError(ValueError)`, `validate_tool_arguments(name: str, arguments: dict) -> dict`) and `rag/guardrails.py` (output filtering). Task 0 verifies they exist before anything else.
- Commit trailer on every commit: `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.
- Merge finished branches to `main` locally without the finishing menu (saved preference). Don't push, and don't start Phase 5, without checking in with Ken.

## Findings from reading the code and the SDK (these shape the plan)

1. **MAJOR — Python version conflict.** The six most recent `mcp` releases on PyPI (2.0.0rc1, 2.0.1, 2.1.0, 2.1.1, 2.2.0, 2.3.0 — the latest, 2026-10-02) all declare `requires_python >=3.10`. The project's CI (and this repo's `PHASEPLAN.md` global constraints) pin **Python 3.9**, and the repo venv is 3.9.6. So the SDK **cannot be added to `requirements.txt`** or imported by anything the 3.9 job collects. (I did not check the 1.x line; the plan doesn't depend on it.) Chosen solution: a separate `requirements-mcp.txt` (just `mcp==2.3.0`), installed *on top of* `requirements.txt` into a **Python 3.11 venv (`.venv-mcp`)**, a **second CI job `mcp`** on 3.11, and MCP tests in a separate directory `tests_mcp/` that the default `pytest` run (`testpaths = tests`) never collects, plus a `conftest.py` that ignores them on < 3.10 as a safety net. Rejected alternatives: bumping the whole project/CI to 3.10+ (changes a global constraint, risks torch/chromadb behavior, and production's Python on Oracle is a separate question); hand-writing a minimal JSON-RPC stdio server that runs on 3.9 (more code to maintain and it wouldn't be "the official SDK" the roadmap asks for). **Verified:** `pip install --dry-run -r requirements.txt mcp==2.3.0` resolves cleanly on 3.11 (the repo's pins don't conflict with the SDK; it needs `pydantic>=2.12`, the repo pins 2.13.5). Not verified: a full install + full existing suite on 3.11 (Task 1 does that).
2. **The 2.x SDK API differs from older tutorials — verified by running it.** Server class is `mcp.server.mcpserver.MCPServer` (not `FastMCP`); register with `server.tool(name=..., description=..., annotations=ToolAnnotations(read_only_hint=True, ...))(callable)` — **bound methods work**; `server.run()` defaults to stdio. The in-process test client is `mcp.Client(server)` (accepts a server object directly, or `StdioServerParameters` for a real subprocess), used as `async with Client(...) as client`, with `client.list_tools()` → `.tools[i].name / .annotations.read_only_hint / .input_schema` and `client.call_tool(name, args)` → `.is_error`, `.content[0].text`, `.structured_content`. Non-object return values are wrapped: a list or dict return arrives as `structured_content["result"]`.
3. **Error text only reaches the client if you raise `ToolError`.** A plain `ValueError` inside a tool surfaces as the generic `Error executing tool <name>` (the message is withheld and logged to stderr). `from mcp.server.mcpserver.exceptions import ToolError` and raise it for anticipated failures (guard rejection, unknown Pokémon) so the model sees e.g. the "Did you mean: Garchomp?" text. Argument-type errors (`n_results="x"`) are rejected by the SDK's own pydantic validation before the tool runs.
4. **Reuse path, and what it drags in.** `bot/agentic.py` exposes public `build_tool_dispatch(records, moves, items, usage, user_id)` returning lambdas for `run_damage_calc`, `get_stored_team`, `get_usage_stats`. We reuse the first and third (one implementation, shared with `/analyze`). Importing `bot.agentic` transitively imports `discord` (via `bot.commands.team`) and `bot.team_store`, so the MCP env needs `discord.py` — which it gets because it installs the full `requirements.txt` anyway (it needs torch/chromadb/sentence-transformers for search). Nothing connects to Discord and `team_store` opens no database unless `get_stored_team` is called, which we never do (`user_id=0` is a dummy).
5. **The bot's data loaders use cwd-relative paths** (`Path("data/processed/...")` in `bot/main.py`), but Claude Code launches an MCP server from whatever directory the user is in. `mcp_server/context.py` therefore anchors paths to the repo root. We can't reuse `bot.main._load_*` anyway (importing `bot.main` builds a whole Discord client module graph).
6. **Search is the only slow tool.** `build_context_block` needs a built index: `ChromaIndex(embedder=SentenceTransformerEmbedder(), ...).build(records, items)` loads sentence-transformers and embeds **887 chunks** (345 Pokémon + 197 items; verified count, none contain newlines). `data/chroma` doesn't exist locally. Decision: **lazy build on first use + a background warm-up thread started at server launch**, so the MCP handshake and the other two tools are instant, and a search call just waits on a lock if the build is still running. The index is **in-memory** (`chromadb.Client()`), rebuilt per launch: no on-disk state to go stale after a data refresh and no second process writing the bot's persisted `data/chroma`. Cost: one embed of 887 chunks per server launch (not yet measured on this machine — Task 7 records it).
7. **`build_context_block` returns one joined `text` string**, not per-chunk text. `SearchBackend` pairs its `retrieved_chunks`/`sources` (positionally aligned — both built from the same `matches`) with a `{chunk_id: chunk}` lookup built from `build_chunks`/`build_item_chunks` to return structured `{id, text, name, chunk_type, distance}` items. A BM25-only hit can carry `distance = inf` (when the vector pool is empty), which is not valid JSON → mapped to `None`.
8. **`calc_response` has more parameters than `/analyze`'s tool schema** (EVs, natures, HP %, screens, spread). `calc_damage` deliberately mirrors the 11-parameter `run_damage_calc` schema so MCP and `/analyze` stay one behavior and one guardrail surface; exposing the extras is a possible follow-up, not in scope.
9. **`scripts/check_pinned_deps.py` hard-codes `requirements.txt`.** A pin in `requirements-mcp.txt` would not be checked. Task 1 adds multi-file support with a new function and a new test file (the existing `tests/test_check_pinned_deps.py` imports `find_undocumented_pins` at the top; its content stays untouched).
10. **Tests in the prototype that exposed real pitfalls (so the plan includes them):** BM25's IDF is 0 for a term present in half the corpus, so a 2-chunk fixture silently returns nothing for a keyword query — the keyword-only test needs ≥ 3 chunks; a stdio subprocess test run from a different `cwd` is what proves both "no stdout pollution" and "no cwd-relative paths".

**How the code in this plan was verified:** I prototyped every module and test file below in a scratch copy of the repo with *stub* Phase 2 modules (`bot/tool_guard.py`, `rag/guardrails.py`), on Python 3.11 with `mcp==2.3.0`: **25 tests passed** (including the stdio subprocess test), `ruff check` was clean, every new file compiled on 3.9, and the smoke client returned real data. What was **not** verified: the real Phase 2 modules (they didn't exist yet), a full `requirements.txt` install on 3.11, the real embedding model build/search, and CI on GitHub.

## Assumptions made (flag if wrong)

- Phase 2 is merged to `main` before this phase starts, with the contract in Global Constraints. If the output-filter function in `rag/guardrails.py` is **not** named `filter_output(text: str) -> str`, Task 0 Step 2 says exactly which two lines to change (one import, one monkeypatch name).
- `validate_tool_arguments` accepts the argument dict in `bot/agentic.py`'s own schema names (`attacker_name`, `defender_name`, `move_name`, …; `name` for usage) and returns the validated dict. It does **not** need to know about `search_pokemon_data` (that tool does its own two-line input check, because it isn't an `/analyze` tool).
- Local Python 3.11 is available at `/opt/homebrew/bin/python3.11` (it is on Ken's Mac). On another machine adjust the path.
- Returning structured data (list/dict) from tools is preferred over a text blob for `search_pokemon_data` and `get_usage_stats`; `calc_damage` returns the calculator's text as-is (that is the one string the model must not re-derive).

## File Structure

| File | Action | Responsibility |
|---|---|---|
| `requirements-mcp.txt` | Create | `mcp==2.3.0` with the pin-comment (installed on top of `requirements.txt`) |
| `scripts/check_pinned_deps.py` | Modify | Also check `requirements-mcp.txt` (new `collect_undocumented_pins`) |
| `tests/test_check_pinned_deps_multi.py` | Create | Test for multi-file pin checking |
| `.gitignore` | Modify | Ignore `.venv-mcp/` |
| `mcp_server/__init__.py`, `__main__.py` | Create | Package + `python -m mcp_server` entry |
| `mcp_server/context.py` | Create | `DataContext`, repo-anchored `load_context()` |
| `mcp_server/search.py` | Create | `SearchBackend`: lazy/threaded index, structured results |
| `mcp_server/tools.py` | Create | `PikaRAGTools`: the 3 tools, guard + `ToolError` mapping |
| `mcp_server/server.py` | Create | `build_server()`, `main()` |
| `tests_mcp/conftest.py` | Create | Fixtures, `FakeSearch`, ignore-on-<3.10 |
| `tests_mcp/test_context.py`, `test_search.py`, `test_tools.py`, `test_server_inprocess.py`, `test_server_stdio.py` | Create | 25 tests |
| `scripts/mcp_smoke_client.py` | Create | Manual check + the README's example session |
| `.github/workflows/test.yml` | Modify | Add a Python 3.11 `mcp` job |
| `README.md` | Modify | "MCP server" section |
| `TAKEAWAYS.md`, `ROADMAP.md`, `STATUS.md` | Modify | Measured numbers, tick Phase 4, state |

Test commands used throughout: main suite `.venv/bin/python -m pytest -q` (3.9); MCP suite `.venv-mcp/bin/python -m pytest tests_mcp -q` (3.11).

---

### Task 0: Preflight (no commit)

- [ ] **Step 1: Confirm Phase 2 is merged and the contract exists**

```bash
cd /Users/knguyen/VSC/PikaRAG/PikaRAG
git switch main && git status --short | wc -l        # expect 0
ls bot/tool_guard.py rag/guardrails.py
grep -n "class ToolArgumentError\|def validate_tool_arguments" bot/tool_guard.py
grep -n "^def " rag/guardrails.py
```
Expected: both files exist; `ToolArgumentError` subclasses `ValueError`; `validate_tool_arguments(name, arguments)` exists. **If either file is missing, STOP and tell Ken** — Phase 4 is ordered after Phase 2 on purpose (one shared guardrail layer). Do not stub them in production code.

- [ ] **Step 2: Find the output-filter function's real name**

From the `grep` above, find the public function that filters/redacts a text string. This plan assumes `filter_output(text: str) -> str`. If it is named differently, make exactly these edits in later tasks and nowhere else: the import line `from rag.guardrails import filter_output` in `mcp_server/tools.py` and its call site, and the monkeypatch name `"filter_output"` in `tests_mcp/test_tools.py` (`test_search_output_goes_through_the_guardrail_output_filter`). If the function takes extra required arguments, stop and ask Ken.

- [ ] **Step 3: Read what `validate_tool_arguments` does to the two tools we reuse**

```bash
grep -n "run_damage_calc\|get_usage_stats" bot/tool_guard.py | head
```
Confirm it handles `run_damage_calc` and `get_usage_stats` by those names. If it rejects names that exist in the real data (e.g. an over-strict allowlist), note it: Task 4's `test_each_tool_works...` and the stdio test call real Pokémon names and will fail loudly, which is the intended signal.

- [ ] **Step 4:** `git switch -c feat/mcp-server`

### Task 1: MCP environment, dependency pin, pin-checker extension

**Files:**
- Create: `requirements-mcp.txt`, `tests/test_check_pinned_deps_multi.py`
- Modify: `scripts/check_pinned_deps.py`, `.gitignore`

**Interfaces — Produces:** `collect_undocumented_pins(paths: list) -> list[str]` in `scripts/check_pinned_deps.py`; a working `.venv-mcp` (Python 3.11) with `requirements.txt` + `requirements-mcp.txt` installed.

- [ ] **Step 1: Failing test** — `tests/test_check_pinned_deps_multi.py`

```python
from scripts.check_pinned_deps import collect_undocumented_pins


def test_collects_undocumented_pins_from_every_existing_file_and_skips_missing_ones(tmp_path):
    documented = tmp_path / "a.txt"
    documented.write_text("# why this pin exists\nfoo==1.0\n")
    undocumented = tmp_path / "b.txt"
    undocumented.write_text("bar==2.0\n")

    result = collect_undocumented_pins([documented, undocumented, tmp_path / "missing.txt"])

    assert result == ["bar==2.0"]
```
Run `.venv/bin/python -m pytest tests/test_check_pinned_deps_multi.py -v` → FAIL (`ImportError`).

- [ ] **Step 2: Implement** — in `scripts/check_pinned_deps.py`, replace the `REQUIREMENTS_PATH = ...` line and `main()` (leave `PIN_RE` and `find_undocumented_pins` untouched):

```python
_ROOT = Path(__file__).resolve().parent.parent
REQUIREMENTS_PATH = _ROOT / "requirements.txt"
# Needs Python >= 3.10 (the mcp SDK), so it lives apart from requirements.txt.
MCP_REQUIREMENTS_PATH = _ROOT / "requirements-mcp.txt"


def collect_undocumented_pins(paths: list) -> list[str]:
    undocumented = []
    for path in paths:
        if path.exists():
            undocumented += find_undocumented_pins(path.read_text().splitlines())
    return undocumented


def main() -> int:
    undocumented = collect_undocumented_pins([REQUIREMENTS_PATH, MCP_REQUIREMENTS_PATH])
    if undocumented:
        print("Pinned dependencies missing an explanatory comment:", file=sys.stderr)
        for dep in undocumented:
            print(f"  - {dep}", file=sys.stderr)
        print(
            "\nAdd a comment line directly above each pin explaining why it's "
            "pinned (see the torch pin in requirements.txt for the pattern).",
            file=sys.stderr,
        )
        return 1
    return 0
```
Run the new test and `tests/test_check_pinned_deps.py` → PASS.

- [ ] **Step 3: Create `requirements-mcp.txt`**

```
# Official MCP Python SDK, used only by mcp_server/. It requires Python >= 3.10
# while the main project and CI stay on 3.9, so it is kept out of
# requirements.txt: install with `pip install -r requirements.txt -r
# requirements-mcp.txt` into a 3.10+ venv (.venv-mcp). 2.3.0 is the version the
# server and its tests were built and verified against.
mcp==2.3.0
```
Add `.venv-mcp/` on its own line to `.gitignore` (the existing `.venv/` entry does not match it).

- [ ] **Step 4: Create the env and prove the stack works on 3.11**

```bash
/opt/homebrew/bin/python3.11 -m venv .venv-mcp
.venv-mcp/bin/pip install -q -r requirements.txt -r requirements-mcp.txt
.venv-mcp/bin/python -c "import torch, transformers, sentence_transformers, chromadb, mcp; print('imports ok')"
.venv-mcp/bin/python -m pytest -q 2>&1 | tail -3
```
Expected: `imports ok`, and the **existing suite passes on 3.11** (this is the one thing the prototype couldn't check; it also tells us whether the repo has any 3.9-only assumption). If the existing suite fails on 3.11, STOP and report which tests — that changes the plan (the MCP env could drop to only the modules it needs).

- [ ] **Step 5:** `.venv/bin/python scripts/check_pinned_deps.py; echo $?` → `0`; `.venv/bin/ruff check .` → clean.
- [ ] **Step 6: Commit** `build: add requirements-mcp.txt and check its pins (mcp SDK needs Python 3.10+)`.

### Task 2: Repo-anchored data loader

**Files:** Create `mcp_server/__init__.py`, `mcp_server/context.py`, `tests_mcp/conftest.py` (shared fixtures used by every later task; full content in Step 1), `tests_mcp/test_context.py`

**Interfaces — Produces:** `DataContext(records: list, moves: list, items: list, usage: dict)` (frozen dataclass); `load_context(root: Optional[Path] = None) -> DataContext`; `REPO_ROOT: Path`.

- [ ] **Step 1: Create `tests_mcp/conftest.py`**

```python
import sys

import pytest

from mcp_server.context import DataContext

# The `mcp` SDK needs Python >= 3.10 while the main project and its CI job
# stay on 3.9, so these tests only run in the dedicated "mcp" CI job (and in
# .venv-mcp locally). On 3.9 they are skipped at collection, not failed.
collect_ignore_glob = ["test_*.py"] if sys.version_info < (3, 10) else []

_RECORDS = [
    {
        "name": "Garchomp",
        "types": ["Dragon", "Ground"],
        "base_stats": {"hp": 108, "attack": 130, "defense": 95, "sp_attack": 80, "sp_defense": 85, "speed": 102},
        "abilities": ["Sand Veil", "Rough Skin"],
        "learnset": ["Earthquake", "Dragon Claw"],
    },
    {
        "name": "Incineroar",
        "types": ["Fire", "Dark"],
        "base_stats": {"hp": 95, "attack": 115, "defense": 90, "sp_attack": 80, "sp_defense": 90, "speed": 60},
        "abilities": ["Blaze", "Intimidate"],
        "learnset": ["Flare Blitz", "Knock Off"],
    },
]
_MOVES = [{"name": "Earthquake", "type": "Ground", "category": "Physical", "power": 100, "accuracy": 100, "pp": 10, "effect": None}]
_USAGE = {"Garchomp": {"moves": [{"name": "Earthquake", "usage_pct": 90.0}], "items": [], "abilities": []}}


@pytest.fixture
def context():
    return DataContext(records=_RECORDS, moves=_MOVES, items=[], usage=_USAGE)


class FakeSearch:
    """Stands in for SearchBackend so tool/server tests never load a model."""

    def __init__(self, results=None):
        self.results = results if results is not None else [
            {"id": "Garchomp-stats", "text": "Garchomp stats.", "name": "Garchomp",
             "chunk_type": "stats", "distance": 0.4}
        ]
        self.calls = []

    def search(self, query, n_results=5):
        self.calls.append((query, n_results))
        return [dict(result) for result in self.results]

    def warm(self):
        raise AssertionError("tests must build the server with warm=False")


@pytest.fixture
def fake_search():
    return FakeSearch()
```

- [ ] **Step 2: Failing test** — `tests_mcp/test_context.py`

```python
import json

from mcp_server.context import load_context


def test_load_context_reads_the_real_repo_data():
    context = load_context()

    assert len(context.records) > 100
    assert any(record["name"] == "Garchomp" for record in context.records)
    assert context.moves and context.items


def test_load_context_does_not_depend_on_the_current_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    assert load_context().records


def test_usage_defaults_to_empty_when_the_file_is_missing(tmp_path):
    (tmp_path / "data/processed").mkdir(parents=True)
    (tmp_path / "data/source").mkdir(parents=True)
    (tmp_path / "data/processed/pokemon_records.json").write_text(json.dumps([{"name": "X"}]))
    (tmp_path / "data/source/vgc_moves.json").write_text(json.dumps({"moves": [{"name": "M"}]}))
    (tmp_path / "data/source/vgc_items.json").write_text(json.dumps([{"name": "I"}]))

    context = load_context(tmp_path)

    assert context.usage == {}
    assert context.moves == [{"name": "M"}]
```
Run `.venv-mcp/bin/python -m pytest tests_mcp/test_context.py -v` → FAIL (`ModuleNotFoundError: mcp_server`).

- [ ] **Step 3: Implement** — `mcp_server/__init__.py`:

```python
"""Read-only MCP server exposing PikaRAG's retrieval, usage stats and damage calc."""
```
`mcp_server/context.py`:

```python
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

# Anchored to the repo, not the current directory: Claude Code launches an
# MCP server from whatever directory the user happens to be in, while the
# bot's own loaders (bot/main.py) use cwd-relative paths.
REPO_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class DataContext:
    records: list
    moves: list
    items: list
    usage: dict


def load_context(root: Optional[Path] = None) -> DataContext:
    base = Path(root) if root is not None else REPO_ROOT
    usage_path = base / "data/processed/pikalytics_usage.json"
    return DataContext(
        records=json.loads((base / "data/processed/pokemon_records.json").read_text()),
        moves=json.loads((base / "data/source/vgc_moves.json").read_text())["moves"],
        items=json.loads((base / "data/source/vgc_items.json").read_text()),
        usage=json.loads(usage_path.read_text()) if usage_path.exists() else {},
    )
```
- [ ] **Step 4:** run the test → 3 PASS. (`conftest.py` imports `mcp_server.context`, so Task 2 is also what makes the rest of `tests_mcp` collectable.)
- [ ] **Step 5: Commit** `feat: add repo-anchored data loader for the MCP server`.

### Task 3: Lazy, thread-safe search backend

**Files:** Create `mcp_server/search.py`, `tests_mcp/test_search.py`

**Interfaces — Consumes:** `build_context_block(index, question, records, items, n_results, bm25_index, with_chunk_ids)`, `ChromaIndex`, `SentenceTransformerEmbedder`, `BM25Index`, `build_chunks`, `build_item_chunks`. **Produces:** `SearchBackend(records, items, index_factory=None)` with `.ensure_ready() -> None`, `.warm() -> threading.Thread`, `.search(query: str, n_results: int = 5) -> list[dict]` where each dict is `{"id", "text", "name", "chunk_type", "distance"}` (`distance` is `float` or `None`).

- [ ] **Step 1: Failing tests** — `tests_mcp/test_search.py`

```python
import threading

import pytest

from mcp_server.search import SearchBackend

_RECORDS = [{
    "name": "Garchomp", "types": ["Dragon", "Ground"],
    "base_stats": {"hp": 108, "attack": 130, "defense": 95, "sp_attack": 80, "sp_defense": 85, "speed": 102},
    "abilities": ["Sand Veil"], "learnset": ["Earthquake"],
}, {
    "name": "Incineroar", "types": ["Fire", "Dark"],
    "base_stats": {"hp": 95, "attack": 115, "defense": 90, "sp_attack": 80, "sp_defense": 90, "speed": 60},
    "abilities": ["Intimidate"], "learnset": ["Flare Blitz"],
}]


class _FakeIndex:
    def __init__(self, matches):
        self._matches = matches

    def query(self, text, n_results=5, where=None):
        return self._matches[:n_results]


def _match(chunk_id="Garchomp-stats", distance=0.4, chunk_type="stats"):
    return {"id": chunk_id, "text": "ignored index text", "distance": distance,
            "metadata": {"pokemon": "Garchomp", "chunk_type": chunk_type}}


class _CountingFactory:
    def __init__(self, matches=None, error=None):
        self.calls = 0
        self._matches = matches if matches is not None else [_match()]
        self._error = error

    def __call__(self, records, items):
        self.calls += 1
        if self._error:
            raise self._error
        return _FakeIndex(self._matches)


def test_search_returns_chunks_with_ids_and_the_stored_chunk_text():
    backend = SearchBackend(_RECORDS, [], index_factory=_CountingFactory())

    results = backend.search("How bulky is Garchomp?")

    assert results[0]["id"] == "Garchomp-stats"
    assert "Dragon/Ground-type" in results[0]["text"]
    assert results[0]["name"] == "Garchomp"
    assert results[0]["chunk_type"] == "stats"
    assert results[0]["distance"] == 0.4


def test_the_index_is_built_once_even_under_concurrent_first_use():
    factory = _CountingFactory()
    backend = SearchBackend(_RECORDS, [], index_factory=factory)

    threads = [threading.Thread(target=backend.search, args=("Garchomp",)) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert factory.calls == 1


def test_warm_builds_in_the_background_and_search_reuses_it():
    factory = _CountingFactory()
    backend = SearchBackend(_RECORDS, [], index_factory=factory)

    backend.warm().join(timeout=5)
    backend.search("Garchomp")

    assert factory.calls == 1


def test_a_failed_build_is_remembered_and_not_retried_on_every_call():
    factory = _CountingFactory(error=RuntimeError("model download failed"))
    backend = SearchBackend(_RECORDS, [], index_factory=factory)

    for _ in range(3):
        with pytest.raises(RuntimeError, match="model download failed"):
            backend.search("Garchomp")

    assert factory.calls == 1


def test_a_keyword_only_hit_with_no_vector_distance_reports_none_not_infinity():
    # Needs >= 2 chunks lacking the term: BM25 IDF is 0 for a term in half the corpus.
    backend = SearchBackend(_RECORDS, [], index_factory=_CountingFactory(matches=[]))

    results = backend.search("Earthquake")

    assert results and all(result["distance"] is None for result in results)
```
Run → FAIL (`ModuleNotFoundError: mcp_server.search`).

- [ ] **Step 2: Implement** — `mcp_server/search.py`

```python
import math
import threading
from typing import Callable, List, Optional

import chromadb

from rag.bm25 import BM25Index
from rag.embed import SentenceTransformerEmbedder, build_chunks, build_item_chunks
from rag.retrieve import build_context_block
from rag.store import ChromaIndex


def _default_index_factory(records: list, items: list) -> ChromaIndex:
    # In-memory index, rebuilt per server launch: no on-disk state to go
    # stale after a data refresh, and no second process writing data/chroma
    # (the bot's persisted collection). Embeds ~900 chunks once.
    index = ChromaIndex(embedder=SentenceTransformerEmbedder(), client=chromadb.Client())
    index.build(records, items=items)
    return index


class SearchBackend:
    """Lazy, thread-safe wrapper around the hybrid retriever.

    Building the index loads sentence-transformers and embeds every chunk --
    far too slow to do before the MCP handshake. The usage and damage tools
    never need it, so it is built on first use (or in the background via
    warm()) and the first search call simply waits for it."""

    def __init__(self, records: list, items: list, index_factory: Optional[Callable] = None):
        self._records = records
        self._items = items
        self._index_factory = index_factory or _default_index_factory
        chunks = [chunk for record in records for chunk in build_chunks(record)]
        chunks += [chunk for item in items for chunk in build_item_chunks(item)]
        self._chunk_by_id = {chunk["id"]: chunk for chunk in chunks}
        self._lock = threading.Lock()
        self._index = None
        self._bm25 = None
        self._error: Optional[Exception] = None

    def ensure_ready(self) -> None:
        with self._lock:
            if self._index is not None:
                return
            if self._error is not None:
                raise self._error
            try:
                self._index = self._index_factory(self._records, self._items)
                self._bm25 = BM25Index(self._records, self._items)
            except Exception as error:
                self._error = error
                raise

    def warm(self) -> threading.Thread:
        """Start building in the background; search() waits on the same lock."""

        def _run() -> None:
            try:
                self.ensure_ready()
            except Exception:
                pass  # stored in self._error and re-raised by the next search()

        thread = threading.Thread(target=_run, name="pikarag-mcp-warm", daemon=True)
        thread.start()
        return thread

    def search(self, query: str, n_results: int = 5) -> List[dict]:
        self.ensure_ready()
        context = build_context_block(
            self._index,
            query,
            records=self._records,
            items=self._items,
            n_results=n_results,
            bm25_index=self._bm25,
            with_chunk_ids=True,
        )
        results = []
        for chunk, source in zip(context["retrieved_chunks"], context["sources"]):
            stored = self._chunk_by_id.get(chunk["id"])
            distance = chunk["distance"]
            results.append({
                "id": chunk["id"],
                "text": stored["text"] if stored else "",
                "name": source["name"],
                "chunk_type": source["chunk_type"],
                "distance": distance if math.isfinite(distance) else None,
            })
        return results
```
- [ ] **Step 3:** run `tests_mcp/test_search.py` → 5 PASS; `.venv/bin/ruff check .` clean.
- [ ] **Step 4: Commit** `feat: add a lazy thread-safe search backend for the MCP server`.

### Task 4: The three tools

**Files:** Create `mcp_server/tools.py`, `tests_mcp/test_tools.py`

**Interfaces — Consumes:** `bot.agentic.build_tool_dispatch`, `bot.commands.ask.MAX_QUESTION_LENGTH` (500), `bot.commands.calc.is_error_response`, `bot.pokemon_lookup.find_record / not_found_message`, Phase 2's `bot.tool_guard.ToolArgumentError / validate_tool_arguments`, `rag.guardrails.filter_output` (see Task 0 Step 2), `SearchBackend` (or anything with `.search(query, n_results)`). **Produces:** `PikaRAGTools(context, search)` with methods `search_pokemon_data(query: str, n_results: int = 5) -> list[dict]`, `get_usage_stats(pokemon: str) -> dict`, `calc_damage(attacker, defender, move, attacker_item=None, attacker_ability=None, attacker_tera=None, defender_item=None, defender_ability=None, defender_tera=None, weather=None, terrain=None) -> str`; constant `MAX_RESULTS = 10`. All anticipated failures raise `mcp.server.mcpserver.exceptions.ToolError` with a human-readable message.

- [ ] **Step 1: Failing tests** — `tests_mcp/test_tools.py`

```python
import pytest
from mcp.server.mcpserver.exceptions import ToolError

import mcp_server.tools as tools_module
from bot.tool_guard import ToolArgumentError
from mcp_server.tools import MAX_RESULTS, PikaRAGTools


@pytest.fixture
def tools(context, fake_search):
    return PikaRAGTools(context, fake_search)


def test_search_returns_the_backends_chunks(tools, fake_search):
    results = tools.search_pokemon_data("How bulky is Garchomp?", n_results=3)

    assert results[0]["id"] == "Garchomp-stats"
    assert fake_search.calls == [("How bulky is Garchomp?", 3)]


def test_search_output_goes_through_the_guardrail_output_filter(tools, monkeypatch):
    monkeypatch.setattr(tools_module, "filter_output", lambda text: "[filtered] " + text)

    assert tools.search_pokemon_data("Garchomp")[0]["text"] == "[filtered] Garchomp stats."


@pytest.mark.parametrize("query, n_results", [("   ", 5), ("x" * 501, 5), ("Garchomp", 0), ("Garchomp", MAX_RESULTS + 1)])
def test_search_rejects_bad_inputs_with_a_readable_tool_error(tools, fake_search, query, n_results):
    with pytest.raises(ToolError):
        tools.search_pokemon_data(query, n_results=n_results)

    assert fake_search.calls == []


def test_usage_stats_returns_the_parsed_stats(tools):
    result = tools.get_usage_stats("garchomp")

    assert result["pokemon"] == "Garchomp"
    assert result["usage"]["moves"][0]["name"] == "Earthquake"


def test_usage_stats_for_a_pokemon_with_no_usage_data_says_so(tools):
    result = tools.get_usage_stats("Incineroar")

    assert result["usage"] is None
    assert "No usage data" in result["note"]


def test_usage_stats_for_an_unknown_pokemon_is_a_tool_error_with_a_suggestion(tools):
    with pytest.raises(ToolError, match="Garchomp"):
        tools.get_usage_stats("Garchompp")


def test_calc_damage_returns_the_deterministic_calc_text(tools):
    result = tools.calc_damage("Garchomp", "Incineroar", "Earthquake")

    assert "Garchomp" in result and "Incineroar" in result


def test_calc_damage_unknown_move_is_a_tool_error(tools):
    with pytest.raises(ToolError, match="move"):
        tools.calc_damage("Garchomp", "Incineroar", "Splash Damage")


def test_calc_damage_sends_only_provided_arguments_through_the_guard(tools, monkeypatch):
    seen = []

    def _spy(name, arguments):
        seen.append((name, dict(arguments)))
        return arguments

    monkeypatch.setattr(tools_module, "validate_tool_arguments", _spy)

    tools.calc_damage("Garchomp", "Incineroar", "Earthquake", weather="Sun")

    assert seen == [("run_damage_calc", {
        "attacker_name": "Garchomp", "defender_name": "Incineroar",
        "move_name": "Earthquake", "weather": "Sun",
    })]


def test_a_guard_rejection_becomes_a_tool_error_carrying_its_message(tools, monkeypatch):
    def _reject(name, arguments):
        raise ToolArgumentError("weather must be one of: Sun, Rain")

    monkeypatch.setattr(tools_module, "validate_tool_arguments", _reject)

    with pytest.raises(ToolError, match="weather must be one of"):
        tools.calc_damage("Garchomp", "Incineroar", "Earthquake", weather="Lava")
    with pytest.raises(ToolError, match="weather must be one of"):
        tools.get_usage_stats("Garchomp")
```
Run → FAIL (`ModuleNotFoundError: mcp_server.tools`).

- [ ] **Step 2: Implement** — `mcp_server/tools.py`

```python
import json
from typing import Any, Dict, List, Optional

from mcp.server.mcpserver.exceptions import ToolError

from bot.agentic import build_tool_dispatch
from bot.commands.ask import MAX_QUESTION_LENGTH
from bot.commands.calc import is_error_response
from bot.pokemon_lookup import find_record, not_found_message
from bot.tool_guard import ToolArgumentError, validate_tool_arguments
from mcp_server.context import DataContext
from mcp_server.search import SearchBackend
from rag.guardrails import filter_output

MAX_RESULTS = 10


class PikaRAGTools:
    """The three read-only tools. Each method is a plain function so it can be
    unit-tested without an MCP session; mcp_server/server.py registers them.

    Damage and usage go through bot.agentic.build_tool_dispatch -- the same
    functions /analyze's model calls -- so there is one implementation, and
    through bot.tool_guard.validate_tool_arguments -- the same guardrail
    layer. get_stored_team is deliberately NOT exposed: it is bound to a
    Discord user id, which an MCP client does not have."""

    def __init__(self, context: DataContext, search: SearchBackend):
        self._context = context
        self._search = search
        self._dispatch = build_tool_dispatch(
            context.records, context.moves, context.items, context.usage, user_id=0
        )

    @staticmethod
    def _guard(name: str, arguments: dict) -> dict:
        try:
            return validate_tool_arguments(name, arguments)
        except ToolArgumentError as error:
            raise ToolError(str(error))

    def search_pokemon_data(self, query: str, n_results: int = 5) -> List[Dict[str, Any]]:
        if not query.strip():
            raise ToolError("query must not be empty.")
        if len(query) > MAX_QUESTION_LENGTH:
            raise ToolError(f"query is too long ({len(query)} characters); keep it under {MAX_QUESTION_LENGTH}.")
        if not 1 <= n_results <= MAX_RESULTS:
            raise ToolError(f"n_results must be between 1 and {MAX_RESULTS}.")
        results = self._search.search(query, n_results=n_results)
        for result in results:
            result["text"] = filter_output(result["text"])
        return results

    def get_usage_stats(self, pokemon: str) -> Dict[str, Any]:
        arguments = self._guard("get_usage_stats", {"name": pokemon})
        record = find_record(self._context.records, arguments["name"])
        if record is None:
            raise ToolError(not_found_message(self._context.records, arguments["name"]))
        raw = self._dispatch["get_usage_stats"](arguments)
        try:
            return {"pokemon": record["name"], "usage": json.loads(raw)}
        except ValueError:
            return {"pokemon": record["name"], "usage": None, "note": raw}

    def calc_damage(
        self,
        attacker: str,
        defender: str,
        move: str,
        attacker_item: Optional[str] = None,
        attacker_ability: Optional[str] = None,
        attacker_tera: Optional[str] = None,
        defender_item: Optional[str] = None,
        defender_ability: Optional[str] = None,
        defender_tera: Optional[str] = None,
        weather: Optional[str] = None,
        terrain: Optional[str] = None,
    ) -> str:
        candidate = {
            "attacker_name": attacker,
            "defender_name": defender,
            "move_name": move,
            "attacker_item": attacker_item,
            "attacker_ability": attacker_ability,
            "attacker_tera": attacker_tera,
            "defender_item": defender_item,
            "defender_ability": defender_ability,
            "defender_tera": defender_tera,
            "weather": weather,
            "terrain": terrain,
        }
        arguments = self._guard("run_damage_calc", {k: v for k, v in candidate.items() if v is not None})
        result = self._dispatch["run_damage_calc"](arguments)
        if is_error_response(result):
            raise ToolError(result)
        return result
```
- [ ] **Step 3:** run `tests_mcp/test_tools.py` → 13 PASS (4 of them the parametrized rejections). If a test that calls the **real** guard (`test_usage_stats_returns…`, `test_calc_damage_returns…`) fails, read the guard's message — it means Phase 2's rules reject something this plan assumed legal; fix the plan's call, not the guard, and tell Ken.
- [ ] **Step 4: Commit** `feat: add read-only search, usage and damage tools for the MCP server`.

### Task 5: Server assembly, in-process session test, stdio subprocess test

**Files:** Create `mcp_server/server.py`, `mcp_server/__main__.py`, `tests_mcp/test_server_inprocess.py`, `tests_mcp/test_server_stdio.py`

**Interfaces — Consumes:** `PikaRAGTools`, `SearchBackend`, `load_context`, `DataContext`. **Produces:** `build_server(context=None, search=None, warm=True) -> MCPServer`; `main() -> None` (honors `PIKARAG_MCP_NO_WARM=1`); `python -m mcp_server` runs the stdio server.

- [ ] **Step 1: Failing tests** — `tests_mcp/test_server_inprocess.py`

```python
import asyncio

from mcp import Client

from mcp_server.server import build_server


def _run(coro):
    return asyncio.run(coro)


def _server(context, fake_search):
    return build_server(context=context, search=fake_search, warm=False)


def test_exactly_the_three_read_only_tools_are_exposed(context, fake_search):
    async def go():
        async with Client(_server(context, fake_search)) as client:
            return (await client.list_tools()).tools

    tools = _run(go())

    assert {tool.name for tool in tools} == {"search_pokemon_data", "get_usage_stats", "calc_damage"}
    assert all(tool.annotations.read_only_hint is True for tool in tools)
    assert not any("team" in tool.name for tool in tools)


def test_each_tool_works_through_a_client_session(context, fake_search):
    async def go():
        async with Client(_server(context, fake_search)) as client:
            search = await client.call_tool("search_pokemon_data", {"query": "Garchomp", "n_results": 2})
            usage = await client.call_tool("get_usage_stats", {"pokemon": "Garchomp"})
            calc = await client.call_tool("calc_damage", {
                "attacker": "Garchomp", "defender": "Incineroar", "move": "Earthquake"})
            return search, usage, calc

    search, usage, calc = _run(go())

    assert not search.is_error and search.structured_content["result"][0]["id"] == "Garchomp-stats"
    assert not usage.is_error and usage.structured_content["result"]["pokemon"] == "Garchomp"
    assert not calc.is_error and "Garchomp" in calc.content[0].text


def test_a_failing_call_is_reported_as_an_error_with_a_readable_message(context, fake_search):
    async def go():
        async with Client(_server(context, fake_search)) as client:
            return await client.call_tool("calc_damage", {
                "attacker": "Garchompp", "defender": "Incineroar", "move": "Earthquake"})

    result = _run(go())

    assert result.is_error
    assert "Garchomp" in result.content[0].text  # the "Did you mean" suggestion survives
```
`tests_mcp/test_server_stdio.py`:

```python
import asyncio
import os
import sys

from mcp import Client, StdioServerParameters

from mcp_server.context import REPO_ROOT


def test_the_server_works_as_a_real_stdio_subprocess_from_any_directory(tmp_path):
    """Spawns `python -m mcp_server` the way Claude Code would. Catches anything
    that writes to stdout (which would corrupt the protocol) and any cwd-relative
    path. Warm-up is disabled so no embedding model is loaded."""
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_server"],
        cwd=str(tmp_path),
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT), "PIKARAG_MCP_NO_WARM": "1"},
    )

    async def go():
        async with Client(params, read_timeout_seconds=60) as client:
            names = {tool.name for tool in (await client.list_tools()).tools}
            usage = await client.call_tool("get_usage_stats", {"pokemon": "Garchomp"})
            calc = await client.call_tool("calc_damage", {
                "attacker": "Garchomp", "defender": "Incineroar", "move": "Earthquake"})
            return names, usage, calc

    names, usage, calc = asyncio.run(go())

    assert names == {"search_pokemon_data", "get_usage_stats", "calc_damage"}
    assert not usage.is_error and not calc.is_error
    assert "Garchomp" in calc.content[0].text
```
Run both → FAIL (`ModuleNotFoundError: mcp_server.server`).

- [ ] **Step 2: Implement** — `mcp_server/server.py`

```python
import os
from typing import Optional

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from mcp_server.context import DataContext, load_context
from mcp_server.search import SearchBackend
from mcp_server.tools import PikaRAGTools

SERVER_INSTRUCTIONS = (
    "Read-only Pokemon VGC doubles data for the current regulation: search "
    "the knowledge base (results carry chunk IDs you can cite), look up "
    "Pikalytics usage stats, and run a deterministic damage calculation. "
    "Always use calc_damage for damage questions; never estimate damage yourself."
)

_READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)


def build_server(
    context: Optional[DataContext] = None,
    search: Optional[SearchBackend] = None,
    warm: bool = True,
) -> MCPServer:
    context = context or load_context()
    search = search or SearchBackend(context.records, context.items)
    tools = PikaRAGTools(context, search)

    server = MCPServer("pikarag", instructions=SERVER_INSTRUCTIONS)
    server.tool(
        name="search_pokemon_data",
        description=(
            "Search PikaRAG's Pokemon stats, movesets and held-item data (hybrid vector + keyword "
            "retrieval). Returns chunks with stable IDs like 'Gyarados-stats' or 'item-Leftovers'."
        ),
        annotations=_READ_ONLY,
    )(tools.search_pokemon_data)
    server.tool(
        name="get_usage_stats",
        description="Competitive usage-rate statistics (moves, items, abilities) for one Pokemon, if available.",
        annotations=_READ_ONLY,
    )(tools.get_usage_stats)
    server.tool(
        name="calc_damage",
        description=(
            "Deterministic VGC damage range for one attacker's move against one defender "
            "(level 50, 31 IVs, neutral stat stages). Use this for any damage question."
        ),
        annotations=_READ_ONLY,
    )(tools.calc_damage)

    if warm:
        search.warm()
    return server


def main() -> None:
    # Stdout carries the MCP protocol on the stdio transport: nothing in this
    # process may print() to it. Warm-up can be disabled for tests.
    server = build_server(warm=os.environ.get("PIKARAG_MCP_NO_WARM") != "1")
    server.run()
```
`mcp_server/__main__.py`:

```python
from mcp_server.server import main

main()
```
- [ ] **Step 3:** `.venv-mcp/bin/python -m pytest tests_mcp -q` → **25 passed** (3 context + 5 search + 13 tools + 3 in-process + 1 stdio).
- [ ] **Step 4:** `.venv/bin/ruff check .` (main 3.9 venv) → clean, and compile-check on 3.9: `for f in mcp_server/*.py tests_mcp/*.py; do .venv/bin/python -m py_compile $f || echo BAD $f; done` → no `BAD`. Then `.venv/bin/python -m pytest -q` → the main suite still passes untouched (it must not collect `tests_mcp`).
- [ ] **Step 5: Commit** `feat: assemble the PikaRAG MCP server (stdio) with in-process and subprocess tests`.

### Task 6: CI job, smoke client, README

**Files:** Modify `.github/workflows/test.yml`, `README.md`; Create `scripts/mcp_smoke_client.py`

- [ ] **Step 1: Add the CI job** — append under `jobs:` in `.github/workflows/test.yml` (same indentation as the existing `test:` job; do not touch that job):

```yaml
  mcp:
    # The mcp SDK needs Python >= 3.10; the main job above stays on 3.9.
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.11"
          cache: pip
          cache-dependency-path: |
            requirements.txt
            requirements-mcp.txt
      - uses: actions/cache@v4
        with:
          path: ~/.cache/huggingface
          key: ${{ runner.os }}-hf-${{ hashFiles('requirements.txt') }}
          restore-keys: |
            ${{ runner.os }}-hf-
      - run: pip install -r requirements.txt -r requirements-mcp.txt
      - run: python -m pytest tests_mcp -q
```
(No ruff step: the main job's `ruff check .` already lints the new directories.)

- [ ] **Step 2: Create the smoke client** — `scripts/mcp_smoke_client.py`

```python
"""Manual check and example session for the PikaRAG MCP server.

Spawns `python -m mcp_server` over stdio, exactly as Claude Code would, and
calls each tool once. Run from the repo root inside .venv-mcp:

    python scripts/mcp_smoke_client.py            # usage + damage (instant)
    python scripts/mcp_smoke_client.py --search   # also search (first call builds the index)
"""
import argparse
import asyncio
import os
import sys
import time
from pathlib import Path

from mcp import Client, StdioServerParameters

REPO_ROOT = Path(__file__).resolve().parent.parent


async def run(include_search: bool) -> None:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_server"],
        # Skip the background model warm-up unless search is being tested.
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT), "PIKARAG_MCP_NO_WARM": "0" if include_search else "1"},
    )
    async with Client(params, read_timeout_seconds=300) as client:
        print("tools:", sorted(tool.name for tool in (await client.list_tools()).tools))

        result = await client.call_tool("get_usage_stats", {"pokemon": "Garchomp"})
        print("\nget_usage_stats(Garchomp):", result.content[0].text[:300], "...")

        result = await client.call_tool(
            "calc_damage", {"attacker": "Garchomp", "defender": "Incineroar", "move": "Earthquake"}
        )
        print("\ncalc_damage(Garchomp -> Incineroar, Earthquake):\n" + result.content[0].text)

        if include_search:
            start = time.monotonic()
            result = await client.call_tool("search_pokemon_data", {"query": "How bulky is Gyarados?", "n_results": 3})
            print(f"\nsearch_pokemon_data (took {time.monotonic() - start:.1f}s incl. index build):")
            for chunk in result.structured_content["result"]:
                print(f"  [{chunk['id']}] {chunk['text'][:90]}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--search", action="store_true", help="also call search_pokemon_data")
    asyncio.run(run(parser.parse_args().search))
```
- [ ] **Step 3: Run it for real and capture the output** (this is the README's example session — paste what it actually prints, don't invent it):

```bash
.venv-mcp/bin/python scripts/mcp_smoke_client.py --search 2>&1 | tee /tmp/mcp-smoke.txt
```
Expected shape (prototype output on current data; numbers may differ after a data refresh):
```
tools: ['calc_damage', 'get_usage_stats', 'search_pokemon_data']

get_usage_stats(Garchomp): { "pokemon": "Garchomp", "usage": { "moves": [ {"name": "Dragon Claw", "usage_pct": 89.4}, ...
calc_damage(Garchomp -> Incineroar, Earthquake):
Garchomp's Earthquake vs Incineroar: 156-186 damage (91.76%-109.41%) (KO chance).
```
The `--search` part is the first run on the real embedder: note its printed seconds (Task 7 records it). If search errors (e.g. model download), stop and report — don't mask it.

- [ ] **Step 4: README section** — insert under `## Architecture` (as a new `### MCP server` subsection after the bullet list, before "See `pika-rag-project-plan.md`"), using the real captured output:

```markdown
### MCP server (local, read-only)

`mcp_server/` exposes three tools to Claude Code / Claude Desktop over stdio:
`search_pokemon_data` (retrieval, results carry chunk IDs), `get_usage_stats`
and `calc_damage` (the same deterministic calculator `/analyze` uses). It
shares `/analyze`'s tool implementations and argument guardrails, never needs
an LLM, and is **not** deployed to the bot server.

It needs Python 3.10+ (the `mcp` SDK), so it runs in its own venv:

    /opt/homebrew/bin/python3.11 -m venv .venv-mcp
    .venv-mcp/bin/pip install -r requirements.txt -r requirements-mcp.txt
    .venv-mcp/bin/python scripts/mcp_smoke_client.py --search   # check it works

Register it with Claude Code (use absolute paths; `PYTHONPATH` is needed
because Claude Code starts the server from whatever directory you are in):

    claude mcp add pikarag --scope user \
      -e PYTHONPATH=/path/to/PikaRAG \
      -- /path/to/PikaRAG/.venv-mcp/bin/python -m mcp_server

Example session (real output of `scripts/mcp_smoke_client.py`):

    <paste the captured output from Step 3 here>

The first `search_pokemon_data` call waits for an in-memory index to finish
building (started in the background at launch); the other two tools answer
immediately. Tests: `.venv-mcp/bin/python -m pytest tests_mcp -q`.
```
- [ ] **Step 5:** `.venv/bin/python -m pytest -q` (main, 3.9) and `.venv-mcp/bin/python -m pytest tests_mcp -q` both green; `.venv/bin/ruff check .` clean; `.venv/bin/python scripts/check_pinned_deps.py` exit 0.
- [ ] **Step 6: Commit** `ci: add a Python 3.11 job for the MCP server; add smoke client and README section`.

### Task 7: Measure, push-and-watch CI, register (Ken), record, merge

- [ ] **Step 1: Measure the new capability** (the roadmap's "measure" rule; there's no "before", so record the cost and the quality of the path):

```bash
.venv-mcp/bin/python - <<'EOF'
import json, time
from mcp_server.context import load_context
from mcp_server.search import SearchBackend

t = time.monotonic(); c = load_context(); print("load_context   %.2fs" % (time.monotonic() - t))
s = SearchBackend(c.records, c.items)
t = time.monotonic(); s.ensure_ready(); print("index build    %.1fs (887 chunks, one-time per launch)" % (time.monotonic() - t))
golden = json.load(open("data/eval/golden_set.json"))
hits = 0; lat = []
for e in golden:
    t = time.monotonic(); ids = {r["id"] for r in s.search(e["question"], n_results=5)}; lat.append(time.monotonic() - t)
    hits += e["source_chunk_id"] in ids
lat.sort()
print("MCP search recall@5: %d/%d   p50 %.0fms  max %.0fms" % (hits, len(golden), lat[len(lat)//2]*1000, lat[-1]*1000))
EOF
```
Record whatever prints. This is **MCP-path** retrieval (entity filter + hybrid RRF), not the CI-gated raw-vector recall@5 of 1.0000 — say so when writing it down. If `hits` < `len(golden) - 2`, stop and tell Ken (the MCP path would be worse than the bot's).

- [ ] **Step 2 (after the Step 5 merge; needs Ken's OK):** ask Ken before `git push origin main`, then `gh run watch` the run. **Both CI jobs must be green**; the new `mcp` job is the first time `setup-python@v5` is asked for 3.11 and the full requirements install on it — if it fails at setup/install, read the log before changing anything (the last CI failure in this repo was a runner-image change, not code).
- [ ] **Step 3 (Ken, human-only): register and try it from Claude Code.** Exact commands, absolute paths for this machine:

```bash
claude mcp add pikarag --scope user \
  -e PYTHONPATH=/Users/knguyen/VSC/PikaRAG/PikaRAG \
  -- /Users/knguyen/VSC/PikaRAG/PikaRAG/.venv-mcp/bin/python -m mcp_server
claude mcp list        # pikarag should show as connected
```
Then in a Claude Code session run `/mcp` (should list `pikarag` with 3 tools) and ask: *"Use pikarag to calc Garchomp's Earthquake into Incineroar, then show Garchomp's usage stats."* For Claude Desktop, add the same command/args/env under `mcpServers` in its config file (Settings → Developer → Edit Config shows the file location on your install). Remove with `claude mcp remove pikarag`. **Phase 4 is only "done" once this works from Claude Code** — the roadmap's done-when says so; unit and subprocess tests alone don't prove it.
- [ ] **Step 4: Record.** `TAKEAWAYS.md` → "Quantifiable changes": the Step 1 numbers (index build seconds, MCP-path recall@5 over the golden set, p50/max search latency), the test count added (25 MCP tests + 1), and the Python-version finding as a lesson (a dependency's floor can force a second environment; CI is where that has to be designed in). Tick the Phase 4 boxes in `ROADMAP.md` (the "Reuse Phase 2's argument validation" box: ticked only if Task 0 found the contract as assumed). Add a Phase 4 resume bullet with real numbers: *"Exposed retrieval, usage stats and damage calculation as a read-only MCP server (3 tools, shared guardrail layer with the Discord agent) used directly from Claude Code; MCP-path retrieval hit X/52 golden questions."* `STATUS.md`: new line under "Shipped features" (local-only, separate Python 3.11 env, not deployed), real test counts, the `STATUS_COMMIT` marker.
- [ ] **Step 5: Whole-branch review and merge.** `/code-review` the branch; fix findings; run both suites + `ruff check .` + `scripts/check_pinned_deps.py`; then merge to `main` locally (saved preference). **Do not push without Ken's go-ahead.**

**Phase 4 done when:** all three tools work from Claude Code locally (Ken confirms in Step 3), the 25 MCP tests run in a green CI job alongside the unchanged 3.9 job, `requirements-mcp.txt` pins are comment-checked, and the numbers are in `TAKEAWAYS.md`.

---

## Self-review (checked against `ROADMAP.md` Phase 4)

**Coverage:**
- "Create `mcp_server/server.py` using the official MCP Python SDK, stdio transport. Pin the dependency with a comment" → Tasks 1, 5 (`requirements-mcp.txt`, `MCPServer.run()` default stdio). ✔
- Tools `search_pokemon_data(query)` (returns chunks **with chunk IDs**), `get_usage_stats(pokemon)`, `calc_damage(attacker, defender, move, ...)` with typed, validated inputs reusing `bot/agentic.py`'s dispatch → Tasks 3–4 (types from annotations validated by the SDK's pydantic layer plus the guard). ✔
- "Reuse Phase 2's argument validation so MCP and `/analyze` share one guardrail layer" → Task 4 `_guard` calls `validate_tool_arguments`; Task 0 verifies the contract. Gap noted honestly: `search_pokemon_data` isn't an `/analyze` tool, so it has its own 3-line check. ✔
- "Tests: each tool function directly, plus one end-to-end test through an in-process MCP client session" → `test_tools.py` (direct), `test_server_inprocess.py` (in-process session); a real stdio subprocess test is added beyond the ask. ✔
- "README section on how to register the server with Claude Code, plus an example session" → Task 6 (example is pasted from a real run, not invented). ✔
- "Done when: all three tools work from Claude Code locally and the tests are in CI" → Task 7 Steps 2–3, and the new `mcp` CI job. ✔
- Global constraints: additive (only workflow, pin-checker, .gitignore, README touched; existing tests untouched), pinned with comment (extended checker), CI cannot reach Ollama (no LLM in any tool), human-only registration. ✔

**Placeholder scan:** no TBD/TODO. The one deliberate hole is the README example session, which is filled by pasting captured real output (Task 6 Step 3 produces it); the Phase 2 filter name has an explicit verify-and-edit-two-lines instruction (Task 0 Step 2).

**Type consistency:** `DataContext` (Task 2) is constructed in `conftest.py` and consumed by `PikaRAGTools` (Task 4) and `build_server` (Task 5); `SearchBackend.search(query, n_results) -> list[dict]` (Task 3) matches `FakeSearch.search` (conftest) and the call in `tools.py`; result keys `id/text/name/chunk_type/distance` are the same in Tasks 3, 4, 5 and the smoke client; tool names `search_pokemon_data / get_usage_stats / calc_damage` are identical in `server.py`, both server tests and the README; `PIKARAG_MCP_NO_WARM` is read in `main()` and set in the stdio test and the smoke client.

**Open risks to watch while executing:** (1) Phase 2's real `validate_tool_arguments` / filter function may differ from the contract (Task 0 catches it before any code is written; tests that hit the real guard will fail loudly if it is stricter than assumed). (2) The first full `requirements.txt` install and full existing suite on Python 3.11 has never been run (Task 1 Step 4); a 3.9-only assumption anywhere in the repo would surface there, and the `mcp` CI job's first run is its first test on GitHub's runner. (3) Index build time and MCP-path recall on the real embedder are unmeasured until Task 7 Step 1; Claude Code's per-tool timeout could be shorter than a cold build on a slow machine — the warm-up thread mitigates it, and the smoke client's `--search` timing will show how close it is. (4) The SDK is on a fast-moving 2.x line; everything here is pinned to 2.3.0 and verified against that exact version, so upgrading it is a deliberate, re-tested change.
