# Watchfloor plan

Status key: [ ] todo · [~] in progress · [x] done (with commit)

## Environment check (2026-12-03)
- git 2.51, uv 0.9.21, Docker 29.1.2 (**daemon not running**: start Docker Desktop), Ollama 0.34.2.
- **Python 3.11 not installed** (have 3.12/3.13): `uv python install 3.11`.
- LLM: `claude -p` (user decision, 2026-12-03), not Ollama/LiteLLM.
- Downloads: `data_anonymized.tar.gz` is 1.64 GB (HF API, 2026-12-03), plus the mysql:9.0 image.
  The spec's ~10 GB is disk use after extraction and import into 8 containers (not measured yet).
- The project folder is not yet a git repo; it must be one for the SecRL submodule.
- SecRL pin: `a1b234f7a846133f08b7b5e1614c5c63b96f3b5c`.

## Status (2026-12-03)
- M1 done (7580f56), M2 done (7e758b8), M3 done (a0d3226).
- M4 done: code (f700e6e), fixes (048fc8a, 9c6b2e5, 9e54202, 8df597b), and the comparison run
  `runs/m4_all8_l2_s7_sonnet` (16 questions = 2 per incident x 8, seed 7; both agents; status complete).
  - 1 Watchfloor record (incident_55 #16) was refused by the model's safety classifier. It is kept as recorded
    and not retried; prompts were not reworded to avoid it.
  - The run was resumed one incident at a time after the system ran low on memory and all Docker containers
    were found removed (cause outside this repo). Containers were rebuilt from the on-disk CSVs.
- M5 done (ee4d485): 122 deterministic AgentGate cases + the live injection eval pass; CI runs on first push.
- M6 done (9c73ee9): README results generated from run files only; a test fails on hand edits.
- Measured disk use: about 34 GB (21 GB extracted CSVs, 11.3 GB MySQL volumes, 1.6 GB tarball). The spec says ~10 GB.
- Memory: Docker's VM grew to ~5 GB while building containers one at a time; `claude -p` peaked at 0.39 GB and
  the runner at 0.62 GB (30 s samples, 2026-12-03 16:12-16:33).

## M1: bench setup + read-only users + health check
- [ ] `git init`, add the uv project (py3.11), add the SecRL submodule at the pin
- [ ] `scripts/setup_bench.ps1` / `.sh`: download `data_anonymized.tar.gz` into `secgym/database/`, `docker pull mysql:9.0`, run SecRL's `setup_docker.sh`
- [ ] Create a read-only MySQL user per container (SELECT and SHOW VIEW only)
- [ ] Health check: each of the 8 containers answers a SELECT as the RO user; write fails
- [ ] Tests + commit

## M2: sql_guard
- [ ] sqlglot guard: allowlist, single statement, no INTO OUTFILE/DUMPFILE, no side-effect functions (SLEEP, BENCHMARK, LOAD_FILE, GET_LOCK…), comment tricks, LIMIT injection, 10 s timeout
- [ ] Large parametrised test table (allowed vs. blocked); blocked-attempt log
- [ ] Commit

## M3: graph + evidence store
- [ ] `claude -p` wrapper (JSON output, built-in tools disabled, model pinned) with disk cache, rate limiter, backoff on usage limits
- [ ] LangGraph nodes and step/row/token caps
- [ ] Evidence store with citation enforcement (flag uncited answers)
- [ ] enrich: MITRE STIX lookup and BM25 runbooks
- [ ] Trial run on 2 questions from one incident (record the run file)
- [ ] Commit

## M4: evaluators + bench runner + baseline
- [ ] Free LLM judge that reproduces SecRL's grading prompt; exact/normalised match
- [ ] Runner over the test split per incident (`--limit`, `--seed`); per-question JSONL and a summary table labelled by evaluator
- [ ] SecRL baseline agent with the same model (needs an adapter from its OpenAI-style client to `claude -p`)
- [ ] Commit

## M5: containment + AgentGate CI
- [ ] Mock actions behind `interrupt()`; resume with `Command(resume=decision)`; off in bench mode
- [ ] AgentGate suites: injection in log content, forbidden statements, containment without approval, citation
- [ ] CI workflow (no DB needed for unit suites)
- [ ] Commit

## M6: README
- [ ] Architecture diagram, reproduction commands, results generated from run files only, the evaluator caveat (not GPT-4o)
- [ ] Commit

## Open questions
- GitHub remote: yes (2026-12-03). Repo name and visibility still to confirm.
- Which model the judge uses (see the answer of 2026-12-03).
- CI can't call `claude -p` without credentials, so AgentGate in CI needs to run against recorded or cached LLM responses.
