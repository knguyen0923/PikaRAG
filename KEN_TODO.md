# Ken's to-do list

Everything else is done and deployed (server at `8282d5b`, `GUARDRAILS=1` on,
MCP server registered). Two optional items remain. Neither is urgent.

---

## 1. Turn on structured `/ask` (optional, $0)

What it does: `/ask` answers in validated JSON and cites only chunks that
retrieval really returned. Measured ~87% correct vs ~67% for plain `/ask`
(same thinking setting). Replies read the same; the Sources line is shorter
and more accurate. A failed answer retries once, then says "I don't know".

How: tell Claude "turn on structured ask". It will:
1. check `LLM_TIMEOUT` on the server (needs to be large enough for a retry),
2. add `STRUCTURED_ASK=1` to `/opt/pikarag/.env` and restart the bot,
3. check the journal for a clean reconnect.

Then try a few `/ask` questions in Discord (your MacBook's Ollama must be on:
`./scripts/llm_toggle.sh status`).

Rollback: delete the `STRUCTURED_ASK=1` line from `/opt/pikarag/.env` and
restart `pikarag-bot.service`.

---

## 2. Bedrock comparison: Qwen vs Claude Haiku (optional, ~$0.03)

Only for the resume line. Skipping it leaves Phase 3 marked "needs AWS" in
`ROADMAP.md`. Full run costs about $0.03 (worst case ~$0.31).

Your steps (about 20 min):
1. [ ] Create or log in to an AWS account.
2. [ ] **First:** AWS Budgets -> create a **$5** monthly budget with an email alert.
3. [ ] Bedrock console -> Model access (in a region that offers it) -> enable
      Claude Haiku 5.5. Model ID used: `global.anthropic.claude-haiku-5-5`.
4. [ ] IAM -> new user with **only** `bedrock:InvokeModel` (policy template in
      `docs/DEPLOYMENT.md`, "Bedrock fallback"). Create an access key.
5. [ ] Install the AWS CLI if needed (`brew install awscli`), then in **your
      own terminal** run `aws configure --profile pikarag-eval` and paste the
      key there. Never paste keys into chat or files.
6. [ ] Tell Claude "AWS is set up" and give the region.

Claude then runs a smoke test, re-estimates cost against a $1 cap, runs the
52 questions x 5 runs plus the 25-case adversarial set on Haiku, and writes the
comparison table and a one-line decision into `TAKEAWAYS.md`.

Do **not** set `BEDROCK_FALLBACK` on the server as part of this. That sends
questions and context to AWS and is a separate decision.
