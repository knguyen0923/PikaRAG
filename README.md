# PikaRAG

A Discord bot for Pokemon VGC (Champions ranked doubles). It combines a
RAG pipeline over PokeAPI + Pikalytics usage data with a ported damage
calculator, so players can look up sets, check usage trends, calculate
damage, and manage a team roster without leaving Discord.

## Status

Deployed and live (Oracle Cloud, systemd-managed, always-on). Data is
current for **Regulation M-C** (345 legal Pokemon).

**Known limitation:** Pikalytics hasn't published a ranked-ladder format
code for M-C yet, so usage-stat fetching (`pipeline/fetch_pikalytics.py`)
is still pointed at M-B's format code as a stand-in. Two species that are
new to M-C (Farfetch'd, Sirfetch'd) have no usage data as a result --
everything else works normally. This isn't fixable from this repo; it
just needs Pikalytics' M-C ladder to accumulate enough data for them to
publish a format code, at which point `PIKALYTICS_FORMAT_CODE` should be
updated and `pipeline.refresh_pikalytics_job` re-run.

## Commands

| Command | Does |
|---|---|
| `/ping` | Check that the bot is responsive. |
| `/ask` | Ask a question about VGC Pokemon stats and movesets. |
| `/analyze` | Like `/ask`, but lets the model call tools (damage calc, stored team, usage stats) before answering. |
| `/stats` | Look up a Pokemon's base stats, types, and abilities. |
| `/moves` | Look up a Pokemon's legal moveset. |
| `/dex` | Browse the current regulation's legal Pokemon roster, Pokedex-style. |
| `/calc` | Calculate a damage range for attacker's move vs defender. |
| `/import` | Import a full Pokemon team from Pokepaste text or a pokepast.es URL. |
| `/scout` | Add or update one Pokemon in a stored team with only what you currently know. |
| `/team` | View the Pokemon currently stored for your team or the opponent's team. |
| `/debug-last` | Show the most recent `/ask` call's full retrieval/answer detail (bot owner only). |
| `/stats-summary` | Show aggregate `/ask` call stats (bot owner only). |
| `/llmstatus` | Check the local LLM's health and circuit breaker state (bot owner only). |

`/import`/`/scout`/`/team` feed stored team data into `/calc` and `/ask`, so
those commands can reference "my Landorus" instead of spelling out a full
spread each time.

## Architecture

- **`pipeline/`** — fetches from PokeAPI + Pikalytics, merges into
  `data/processed/pokemon_records.json` + `pikalytics_usage.json`
- **`damage_calc/`** — a Python port of `@smogon/calc`'s damage formula
- **`rag/`** — embeds and retrieves Pokemon data, answers `/ask` via a
  locally-run LLM (Ollama, reached over Tailscale)
- **`bot/`** — the Discord bot itself (`discord.py`), one file per slash
  command under `bot/commands/`
- **`deploy/`** — systemd units + timers and an Oracle Cloud cloud-init
  script for always-on hosting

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

    tools: ['calc_damage', 'get_usage_stats', 'search_pokemon_data']

    get_usage_stats(Garchomp): {
      "pokemon": "Garchomp",
      "usage": {
        "moves": [
          {
            "name": "Dragon Claw",
            "usage_pct": 89.4
          },
          {
            "name": "Rock Slide",
            "usage_pct": 82.0
          },
          {
            "name": "Earthquake",
            "usage_pct": 80.7
          },
          {
            "name": " ...

    calc_damage(Garchomp -> Incineroar, Earthquake):
    Garchomp's Earthquake vs Incineroar: 156-186 damage (91.76%-109.41%) (KO chance).

    search_pokemon_data (took 30.1s incl. index build):
      [Gyarados-stats] Gyarados is a Water/Flying-type Pokemon with base stats HP 95, Attack 125, Defense 79, Sp.
      [Gyarados-moveset] Gyarados's legal moveset includes: Aqua Tail, Attract, Avalanche, Bind, Bite, Blizzard, Bo

The first search needs network to download the embedding model unless
`HF_HUB_OFFLINE=1` is set with the model already cached.

The first `search_pokemon_data` call waits for an in-memory index to finish
building (started in the background at launch); the other two tools answer
immediately. Tests: `.venv-mcp/bin/python -m pytest tests_mcp -q`.

Opt-in flags (all default off; see `.env.example` and `docs/DEPLOYMENT.md`):
`GUARDRAILS`, `STRUCTURED_ASK`, `ANALYZE_ENGINE=langgraph`, `BEDROCK_FALLBACK` (+ `BEDROCK_*`).

See `docs/history/original-project-plan.md` (the original pre-build plan, kept
for history) and `docs/superpowers/` for design docs behind each shipped
feature. `ROADMAP.md` has the phase plan and `TAKEAWAYS.md` the measured results.

## Setup

```bash
python3.11 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env   # fill in DISCORD_TOKEN, LLM_HOST (see docs/DEPLOYMENT.md)
.venv/bin/python -m pipeline.refresh_job
.venv/bin/python -m pipeline.refresh_pikalytics_job
.venv/bin/python -m bot.main
```

For always-on deployment (systemd + Oracle Cloud), see `docs/DEPLOYMENT.md`.

## Testing

```bash
pytest -q
```

## Evaluation

`data/eval/golden_set.json` is an auto-generated golden Q&A set (see
`eval/generate_golden_set.py`), used two ways:

- **Retrieval quality (`recall@5`)** runs as a normal test in CI
  (`tests/test_eval_retrieval.py`) — no live LLM involved, just the
  embedding model and Chroma.
- **Answer quality** exercises the full `/ask` path against a live Ollama
  model, on demand (not run in CI, since CI has no Tailscale access to
  whichever machine is serving Ollama):
  ```bash
  .venv/bin/python -m scripts.run_eval --with-answers
  ```
  Requires `LLM_HOST` (and optionally `LLM_MODEL`/`LLM_TIMEOUT`) in the
  shell environment first, e.g. `set -a; source .env; set +a`.

  Run this after a retrieval/prompt change or a model swap, from a machine
  with tailnet access (the Oracle Cloud instance or a dev machine joined to
  the same tailnet).

Regenerate the golden set after a data refresh with:
```bash
.venv/bin/python -m eval.generate_golden_set
```
Review the diff before committing — this is a deliberate step, not
automatic.
