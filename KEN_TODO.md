# Ken's to-do list (everything Claude can't or shouldn't do)

Written 2026-12-04. Code, tests, CI and write-ups are finished on `main`.
Everything below is optional or yours to decide. Ordered by value; nothing
here blocks anything else unless it says so.

Total money if you do everything: **~$0** (Bedrock comparison ~$0.03, optional).

---

## 1. ~~Deploy the new code to Oracle~~ DONE 2026-12-04 (server at `8282d5b`, `/ping` verified)

Kept for reference (next deploy):

Why: `main` has Phases 2-5 but the server still runs the old code. All new
features default **off**, so deploying changes nothing visible until you flip a
flag. It is safe to do this first.

```bash
ssh -i ~/.ssh/pikarag-oci.key ubuntu@<server-ip>

# on the server
sudo -u pikarag bash -c 'cd /opt/pikarag && git pull && .venv/bin/pip install -q -r requirements.txt'
sudo systemctl restart pikarag-bot.service
sudo journalctl -u pikarag-bot.service -n 20 --no-pager
```

Expected:
- pip installs `boto3` and **downgrades `urllib3` to 1.26**. That is normal.
- Journal shows a clean Discord gateway reconnect, no traceback.
- Try `/ping`, `/ask`, `/analyze` in Discord. They should behave exactly as before.

If something breaks: `git -C /opt/pikarag checkout <previous-commit>` then
restart. The previous server commit was `2b36116`.

Option: tell Claude "deploy it" and it will run the commands above (your
auto-deploy memory allows this for bot-runtime changes). Say so explicitly,
because `RESUME.md` also says production is read-only for Claude.

---

## 2. ~~Register the MCP server in Claude Code~~ DONE 2026-12-04 (verified from Claude Code)

Kept for reference:

Phase 4 is only "done" once this works from Claude Code.

```bash
claude mcp add pikarag --scope user \
  -e PYTHONPATH=/Users/knguyen/VSC/PikaRAG/PikaRAG \
  -- /Users/knguyen/VSC/PikaRAG/PikaRAG/.venv-mcp/bin/python -m mcp_server

claude mcp list          # pikarag should show as connected
```

Then in a Claude Code session run `/mcp` and ask:

> Use pikarag to calc Garchomp's Earthquake into Incineroar, then show Garchomp's usage stats.

Success = you get a damage range and a usage-stats JSON. First call can take
~10 s while the index builds (`PIKARAG_MCP_NO_WARM` skips the warm-up).

If it fails: `.venv-mcp/bin/python scripts/mcp_smoke_client.py --search`
from the repo root tells you whether the server itself works.

---

## 3. ~~Server housekeeping~~ DONE 2026-12-04

Done by Claude over SSH: removed the stale Anthropic comment from `/opt/pikarag/.env` (there was no key), uninstalled the `anthropic` package, confirmed `MENTION_CHANNEL_IDS` is set, and the bot connects with the Message Content Intent (Discord refuses the connection otherwise). Backup of the old `.env` is `/opt/pikarag/.env.bak-20261204`. Original checklist:

On the server (`/opt/pikarag/.env`, Discord Developer Portal):

- [ ] Discord Developer Portal: confirm **Message Content Intent** is enabled
      (needed for `CONVERSATION_CHANNEL_IDS` / `MENTION_CHANNEL_IDS`).
- [ ] `grep MENTION_CHANNEL_IDS /opt/pikarag/.env` - set it if you want
      @mention answers.
- [ ] Remove the stale `ANTHROPIC_API_KEY` (or any anthropic mention) from
      `/opt/pikarag/.env`; it is unused.
- [ ] `sudo -u pikarag /opt/pikarag/.venv/bin/pip uninstall -y anthropic`
      (unused package; a test guards against code importing it).

---

## 4. Decide which flags to turn on (0-10 min each)

All are in `/opt/pikarag/.env`; restart `pikarag-bot.service` after each
change. Roll back by deleting the line and restarting.

| Flag | Recommendation | Why |
|---|---|---|
| `GUARDRAILS=1` | **ON since 2026-12-04** (Ken's call) | Cut attack success 12% -> ~5% (8% with structured on). Golden accuracy dropped 1.5 questions over 6 reps (gate <= 2: met; 3 reps alone showed 2.3). Attack numbers rest on only 25 cases. Reasonable to enable if you want it; see `TAKEAWAYS.md`. |
| `STRUCTURED_ASK=1` | Optional, later | Validated JSON + citation checks; ~96-98% valid first try. **Set `LLM_TIMEOUT=60` first.** |
| `ANALYZE_ENGINE=langgraph` | **Skip** | Measured no better than native (93% vs 97% pass, similar speed) and needs Python >= 3.10 on the server. |
| `BEDROCK_FALLBACK=1` | **Skip** | Sends questions + context to AWS. Only worth it if you want an answer when your MacBook is off. |

---

## 5. Bedrock comparison (OPTIONAL - only for the resume line)

Cost: **~$0.03** for the full run (52 questions x 5 runs, structured), worst
case ~$0.31. Haiku 5.5 list price is $0.10 / $0.50 per million tokens;
check the **Bedrock** price page too, it can differ.
Skip this and Phase 3 simply stays "needs AWS" in `ROADMAP.md`.

Steps (about 20 min):

1. [ ] Create an AWS account (or use an existing one).
2. [ ] **First:** AWS Budgets -> create a **$5** monthly budget alert.
3. [ ] Bedrock console -> Model access -> enable Claude Haiku 5.5.
4. [ ] IAM -> new user with **only** `bedrock:InvokeModel` (policy template in
      `docs/DEPLOYMENT.md`, "Bedrock fallback"). Create an access key.
5. [ ] In **your own terminal** (never paste keys into chat or files):
      `aws configure --profile pikarag-eval`
6. [ ] Tell Claude "AWS is set up". It will run the smoke test and the
      N=5 runs with:
      `BEDROCK_MODEL_ID=global.anthropic.claude-haiku-5-5`,
      `BEDROCK_REGION=<your region>`, prices from step above,
      `BEDROCK_MONTHLY_CAP_USD=1`
      then build the table and write the one-line decision into `TAKEAWAYS.md`.

Do not set `BEDROCK_FALLBACK` on the server as part of this.

---

## 6. Small leftovers

- [ ] Optional: delete merged local branches
      `git branch -d feat/guardrails feat/bedrock feat/mcp-server feat/langgraph feat/structured-ask`
- [ ] Re-check Pikalytics later for a Regulation M-C format code (Farfetch'd and
      Sirfetch'd have no usage data). Update `PIKALYTICS_FORMAT_CODE` in
      `pipeline/fetch_pikalytics.py` and re-run `refresh_pikalytics_job`.
- [ ] Phase 5 Option B (Databricks) was deliberately not built. Only pick it up
      if you want it; it needs your Databricks account.

---

## Quick order if you only have 30 minutes

1. Housekeeping (section 3).

Skip sections 4-5 unless you have a reason.
