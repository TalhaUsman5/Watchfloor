You are building Watchfloor, a SOC Tier-1 investigation agent benchmarked on Microsoft's ExCyTIn-Bench (repo: microsoft/SecRL; data: huggingface.co/datasets/anandmudgerikar/excytin-bench).

CONSTRAINTS
- Python 3.11 (the benchmark requires it), uv, LangGraph, Pydantic v2, sqlglot, pytest. Windows 11 + Docker Desktop host.
- Free, no-billing models only via LiteLLM: Ollama (default), Groq free plan, Gemini free tier. Token-bucket limiter + backoff on 429. Disk cache for all LLM calls.
- The benchmark's evaluator is GPT-4o (paid). Implement a pluggable evaluator: (a) free LLM judge reproducing the benchmark's grading prompt, (b) exact/normalised match for entity answers. Always label which evaluator produced a number.
- Do not modify benchmark questions, data or splits. Pin the SecRL commit.

SETUP TASKS
1. scripts/setup_bench.ps1 and .sh: clone SecRL as a submodule, download data_anonymized.tar.gz into secgym/database/, docker pull mysql:9.0, run scripts/setup_docker.sh (8 containers, ~10 GB). Verify each container answers a SELECT.
2. Create a read-only MySQL user per container; Watchfloor must connect only with it.

ARCHITECTURE
1. graph/: intake -> hypothesis_planner -> loop(schema_explorer | sql_tool | enrich) -> evidence_builder -> answer. Hard caps: 25 steps (matching the paper), max rows per result, max tokens.
2. sql_guard/: parse with sqlglot; allow only SELECT/SHOW/DESCRIBE; reject multiple statements, comments-based tricks, INTO OUTFILE, functions with side effects; inject LIMIT; 10 s timeout. Log every blocked attempt.
3. evidence/: store findings (query_id, sql, row hash, summary); the final answer must cite query_ids; uncited answers are flagged.
4. enrich/: offline MITRE ATT&CK lookup from STIX JSON in data/mitre; local runbook search (simple BM25 is fine).
5. containment/: mock revoke_session/block_ip/disable_user behind LangGraph interrupt(); resume via Command(resume=decision). Disabled in bench mode.
6. bench/: runner over the test split per incident, with --limit and --seed; writes per-question JSONL and a summary table; also runs the SecRL baseline agent with the same model for comparison.
7. evals/agentgate/: suites for SQL-injection-style prompts in log content, forbidden statements, containment-without-approval, evidence citation.

MILESTONES (tests + commit each)
M1 bench setup scripts + read-only users + health check
M2 sql_guard with a large unit-test table of allowed/blocked queries
M3 graph + evidence store; trial run on 2 questions from one incident
M4 evaluators (free judge + exact match) + bench runner + baseline comparison
M5 containment interrupt demo + AgentGate in CI
M6 README: architecture diagram, reproduction commands, results generated from run files only, evaluator caveat stated

WORKING RULES
- Begin with CLAUDE.md and PLAN.md; ask before changing scope.
- Never fabricate results; every number cites its run file, models, subset and date.