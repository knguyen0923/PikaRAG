# PikaRAG — Resume Point

Nothing in progress. All Phase 0-5 code is on `main` and all live eval
results are written into `TAKEAWAYS.md` (raw `data/eval/results/` deleted).
Use `STATUS.md` for state and `KEN_TODO.md` for Ken's remaining steps.

## Remaining work is Ken's

Deploy to Oracle, register the MCP server, optional Bedrock/Haiku runs,
server housekeeping, flag decisions: all in `KEN_TODO.md` with commands.
If Ken wants Claude to deploy, say so explicitly (production is otherwise
read-only for Claude; memory `pikarag_auto_deploy_bot_changes` allows it for
bot-runtime commits).

## Known deferred minors (not blockers)

- `clean_block` 2000-char cap can truncate a large `get_usage_stats` JSON when
  `GUARDRAILS=1` on the Discord path (MCP path avoids it).
- `filter_output` only strips `http(s)://` links; bare domains pass.
- MCP failed-index-build ToolError text isn't passed through `filter_output`.
- `fallback_note()` runs a small sqlite query on the event loop.
- Cleanup items not applied (low value): #9 MCP dispatch double lookup
  (commented), #12 flag-kwargs pattern, #28 naming (`attacker_name` vs
  `attacker`; documented in `rag/guardrails.py`). See
  `.superpowers/sdd/cleanup-findings.md`.

## Session-standing preferences

- Default to merging a finished feature branch to `main` locally without the
  finishing menu when tests are green (memory `pikarag_default_merge_to_main`).
- Commit attribution: follow the session's own system-level instructions.
- Production is read-only for Claude unless Ken asks for a deploy.
