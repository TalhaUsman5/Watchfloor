# Watchfloor — guidance for Claude

Watchfloor is a SOC Tier-1 investigation agent, benchmarked on Microsoft's ExCyTIn-Bench
(repo `microsoft/SecRL`, data `huggingface.co/datasets/anandmudgerikar/excytin-bench`).
`Watchfloor.md` is the source spec. `PLAN.md` tracks milestones. Ask before changing scope.

## Hard rules
- **Never fabricate results.** Every number in docs or the README must cite its run file,
  the model(s), the subset, the date, and **which evaluator** produced it (free LLM judge or exact match).
- **Do not modify** benchmark questions, data, or splits. SecRL is a git submodule pinned to a fixed commit
  (`a1b234f7a846133f08b7b5e1614c5c63b96f3b5c`, HEAD on 2026-12-03). Change the pin only on purpose.
- **The LLM is Claude, through the `claude -p` CLI** (headless Claude Code, on the user's subscription). This replaces
  the spec's LiteLLM/Ollama default (user decision, 2026-12-03). No API keys. Every call goes through the disk cache
  plus a rate limiter with backoff when usage limits are hit. Results name the exact model passed with `--model`.
- **The DB is read-only.** Watchfloor connects only as the read-only MySQL user. Every SQL statement passes
  `sql_guard` (sqlglot parse; SELECT/SHOW/DESCRIBE only; one statement; LIMIT injected; 10 s timeout). Blocked attempts are logged.
- **Containment is mocked** and sits behind a LangGraph `interrupt()`. It is disabled in bench mode.
- Each milestone ends with passing tests and a commit.

## Stack
Python 3.11 (pinned by the benchmark; `uv python install 3.11`), uv, LangGraph, Pydantic v2, sqlglot, pytest.
LLM backend: a `claude -p --output-format json` subprocess wrapper in `llm/`. Host: Windows 11 + Docker Desktop (8 MySQL 9.0 containers, ~10 GB). Shell scripts ship as both `.ps1` and `.sh`.

## Layout (target)
```
src/watchfloor/
  graph/        intake -> hypothesis_planner -> loop(schema_explorer | sql_tool | enrich) -> evidence_builder -> answer
  sql_guard/    sqlglot-based allowlist guard
  evidence/     findings store (query_id, sql, row hash, summary); citation check
  enrich/       offline MITRE ATT&CK (STIX in data/mitre) + BM25 runbook search
  containment/  mock revoke_session / block_ip / disable_user behind interrupt()
  llm/          claude -p wrapper, disk cache, rate limiter
bench/          runner, evaluators (free judge, exact match), baseline comparison
evals/agentgate/  adversarial suites
scripts/        setup_bench.{ps1,sh}, health check, read-only user creation
third_party/SecRL  (submodule)
```

## Agent limits
At most 25 steps (as in the paper), and caps on rows per result and on tokens.

## Commands
- `uv sync` · `uv run pytest` · `uv run python -m bench.run --limit N --seed S` (once built)
