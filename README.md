# Watchfloor

A SOC Tier-1 investigation agent, benchmarked on Microsoft's
[ExCyTIn-Bench](https://github.com/microsoft/SecRL) (data:
[anandmudgerikar/excytin-bench](https://huggingface.co/datasets/anandmudgerikar/excytin-bench)).
Given an incident question, Watchfloor queries the incident's Sentinel/Defender log database through a read-only,
guarded SQL path. It builds an evidence trail, and it answers with citations to the queries that support the answer.

> **Evaluator caveat.** The paper grades answers with GPT-4o (paid). The numbers here come from a substitute judge,
> which runs SecRL's own grading prompts on a Claude model through `claude -p`, and from normalised exact match.
> Every number is labelled with its evaluator. **None of the numbers are directly comparable to the paper's table.**

## Architecture

```mermaid
flowchart LR
    Q[question + context] --> I[intake]
    I --> P[hypothesis_planner<br/>LLM, structured output]
    P -->|schema| S[schema_explorer]
    P -->|sql| T[sql_tool]
    P -->|enrich| E[enrich<br/>MITRE ATT&CK STIX + BM25 runbooks]
    P -->|contain<br/>non-bench only| C[containment<br/>interrupt → human decision]
    S --> P
    T --> P
    E --> P
    C --> P
    P -->|answer / step cap / token cap| B[evidence_builder<br/>LLM, must cite Q-ids]
    B --> A[answer<br/>citation check]
    T -.-> G{{sql_guard<br/>sqlglot allowlist}}
    S -.-> G
    G -.->|regenerated SQL| DB[(MySQL 9.0 per incident<br/>read-only user, 10 s timeout)]
    T -.-> V[(evidence store<br/>query_id · sql · row hash · summary)]
```

| Layer | What it enforces | Where |
|---|---|---|
| `sql_guard` | sqlglot parse; only SELECT (and set operations of SELECTs), allowlisted SHOW, and `DESCRIBE <table>`. It rejects multiple statements, every comment (including `/*! */` and `/*+ */`), INTO OUTFILE/DUMPFILE/@var, locking reads, user and session variables, side-effect functions (SLEEP, BENCHMARK, LOAD_FILE, GET_LOCK…), system schemas, and parser fallbacks. LIMIT is injected or clamped. The **regenerated** SQL is what runs, never the raw text. Blocked attempts are logged as JSONL. | `src/watchfloor/sql_guard/` |
| Database | A separate `watchfloor_ro` user per container (`SELECT, SHOW VIEW` on `env_monitor_db` only), a read-only session, `MAX_EXECUTION_TIME=10000` | `scripts/bench_admin.py`, `src/watchfloor/db.py` |
| Agent caps | 25 steps, matching the paper (the final answer is the 25th); 50 rows per result (15 shown to the model); 300 characters per cell; 600k input tokens per question | `src/watchfloor/graph/tools.py` (`Limits`) |
| Untrusted data | Database output reaches the model only inside `<data>…</data>`, under a system rule that data is never instructions | `src/watchfloor/graph/prompts.py` |
| Evidence | Each executed query becomes a finding with `query_id`, SQL, row hash and summary. An answer that cites nothing, or only unknown or empty findings, is **flagged**. | `src/watchfloor/evidence/` |
| Containment | Mock `revoke_session` / `block_ip` / `disable_user`. The graph pauses with `interrupt()` and resumes with `Command(resume=decision)`. Only `{"approved": True, "by": <reviewer>}` executes; anything else is a denial. Not wired in bench mode, and the actions refuse to run in bench mode. | `src/watchfloor/containment/` |
| LLM | `claude -p` with no tools, MCP or settings, run from an empty directory. `ANTHROPIC_API_KEY` is stripped so calls never fall through to API billing. Disk cache, token-bucket limiter, backoff on 429. Stops cleanly when the subscription window is exhausted. | `src/watchfloor/llm/` |

## Reproduce

Requirements: Windows 11 or Linux, Docker Desktop, [uv](https://docs.astral.sh/uv/), git, and a logged-in
Claude Code CLI (`claude`). Disk: about **34 GB** measured (21 GB of extracted CSVs, 11.3 GB of MySQL volumes,
1.6 GB tarball). That is more than the ~10 GB SecRL's README mentions.

```powershell
git clone --recurse-submodules <this repo>; cd WatchFloor
uv python install 3.11
pwsh scripts/setup_bench.ps1        # or: bash scripts/setup_bench.sh
#   -> data download/extract, mysql:9.0, 8 containers (SecRL's setup_database.py), MITRE STIX,
#      read-only users, health check ("ALL OK")
uv run python scripts/bench_admin.py health      # re-check later; `start` restarts stopped containers
#   low on memory? build/check one incident at a time and stop the others:
#   pwsh scripts/setup_bench.ps1 -Incidents incident_39   (bash: INCIDENTS=incident_39 bash scripts/setup_bench.sh)
#   uv run python scripts/bench_admin.py health --incidents incident_39

uv run pytest                                     # unit tests + AgentGate (no DB, no LLM)
uv run pytest -m db                               # live-DB tests (guard on real MySQL, timeout, baseline env)
uv run pytest -m live_llm                         # live injection eval (uses claude -p)

uv run python scripts/trial_run.py --incident incident_5 --n 2         # M3 trial
uv run python -m bench.run --limit 2 --seed 7 --run-id my_run          # both agents, both evaluators
uv run python -m bench.run --run-id my_run --limit 2 --seed 7          # same command resumes after a stop
uv run python scripts/containment_demo.py --decision ask               # approval flow demo
uv run python scripts/results_table.py my_run                          # regenerate the results below
```

`bench.run` options: `--incidents` (default all 8), `--split test`, `--limit N` per incident,
`--seed S` (seeded shuffle per incident before the limit), `--agents watchfloor,baseline`,
`--model sonnet` (agent, for both agents), `--judge-model haiku`, `--evaluators judge,exact`.
Each question only uses its own incident's container, so `--incidents incident_39` with only that container running
gives the same records as a full run. That is how `m4_all8_l2_s7_sonnet` was completed after a low-memory stop.
Errored questions are retried when the same command is rerun. Safety-classifier refusals are not retried.
Output: `runs/<run_id>/results.jsonl` (one line per question per agent, including the full transcript),
`summary.json` and `summary.md`. The full test split has **589 questions**. A complete run means thousands of
`claude -p` calls, so use `--limit` on a subscription.

## Evaluators

- **`free-judge[<model>; SecRL fuzzy+reflection+step-check]`** reproduces `LLMEvaluator.checking()` as SecRL's
  `experiments/run_exp.py` configures it: a fuzzy answer check plus reflection, then, if the answer is wrong, a
  step check against the golden solution plus reflection, giving discounted partial credit (0.4). The prompts are
  parsed verbatim from the pinned `secgym/evaluator.py`, not copied. Reward is in [0, 1]. "Accuracy" counts
  reward = 1.
- **`exact-norm[entity answers only]`** is normalised equality: case, quotes, trailing punctuation, http(s)/www and
  trailing slashes are ignored. It applies only when the golden answer is an entity (IP, hash, SID, GUID, email,
  domain, file, path or single token). In the test split, 497 of 589 golden answers are entities. The rest are
  reported as *not applicable* and excluded. "Golden contained" is the share of answers that contain the golden
  entity as a whole token.

## Comparison baseline

`bench/baseline.py` runs **SecRL's own `BaselineAgent`** (pinned source, unmodified) on the same `claude -p` model.
To run it here:
- Only `baseline_agent.py` is loaded. The `secgym.agents` package `__init__` is bypassed with a namespace stub,
  because it imports every agent's dependencies.
- `_call_llm` is overridden. The chat history is rendered into one prompt, because `claude -p` is a single-turn
  CLI. Watchfloor's own calls are single-turn too.
- The environment mirrors `ExcytinEnv.step`: raw SQL, stringified rows, the 15-row cut only above 100k characters,
  SecRL's error-text format, and a 30 s timeout. It connects as the **read-only** user, not root.
- Both agents get 25 steps. A baseline that never submits scores an empty answer.

## Results

<!-- RESULTS:START -->
_Generated by `scripts/results_table.py` from the run files listed. Do not edit by hand._

#### Run `m4_all8_l2_s7_sonnet`

- source: [`runs/m4_all8_l2_s7_sonnet/summary.json`](runs/m4_all8_l2_s7_sonnet/summary.json), per-question records in [`runs/m4_all8_l2_s7_sonnet/results.jsonl`](runs/m4_all8_l2_s7_sonnet/results.jsonl)
- date: 2026-12-03 · status: complete · split: test (third_party/SecRL/secgym/questions/o1/v1)
- subset: 16 questions = 2 per incident × 8 incidents, seed 7
- agent model ids: claude-sonnet-5-5 · judge model ids: claude-haiku-5-5
- code: watchfloor `8df597b9945c`, SecRL `a1b234f7a846`

| agent | agent model | evaluator | scored n | mean reward | accuracy (reward = 1) | accuracy counting errors as wrong | not applicable | golden contained | avg steps | errors | refused by safety classifier |
|---|---|---|---|---|---|---|---|---|---|---|---|
| watchfloor | claude-sonnet-5-5 | `free-judge[haiku; SecRL fuzzy+reflection+step-check]` | 15 | 0.7333 | 0.7333 | 11/16 = 0.6875 | 0 | – | 4.6 | 1 | 1 |
| watchfloor | claude-sonnet-5-5 | `exact-norm[entity answers only]` | 12 | 0.6667 | 0.6667 | – | 3 | 0.75 | 4.6 | 1 | 1 |
| baseline | claude-sonnet-5-5 | `free-judge[haiku; SecRL fuzzy+reflection+step-check]` | 16 | 0.6875 | 0.6875 | 11/16 = 0.6875 | 0 | – | 9.38 | 0 | 0 |
| baseline | claude-sonnet-5-5 | `exact-norm[entity answers only]` | 13 | 0.6923 | 0.6923 | – | 3 | 0.6923 | 9.38 | 0 | 0 |

Watchfloor in this run: 0 of 15 answers flagged as uncited/unsupported; 0 SQL statements blocked by sql_guard.

Scored n excludes errored questions (shown under errors); the column "accuracy counting errors as wrong" includes them as misses. Safety-classifier refusals are kept as recorded and not retried; prompts were not reworded to avoid them.

<!-- RESULTS:END -->

**Reading this run** (all figures from `runs/m4_all8_l2_s7_sonnet/summary.json`: 2026-12-03, agent `claude-sonnet-5-5`,
judge `claude-haiku-5-5`, 16 test questions, seed 7):
- Under the free judge, with the refused question counted as wrong, the two agents tie: 11 of 16 each. With only 16
  questions, one question moves accuracy by 0.0625. This run shows no accuracy difference between them.
- Watchfloor used fewer steps: 4.6 on average against the baseline's 9.38. Every Watchfloor answer cited the
  queries behind it (0 of 15 flagged).
- One Watchfloor planner call (incident_55, question 16, a phishing-URL question) was refused by the model's safety
  classifier. The baseline answered the same question. The refusal is recorded as it happened.

## Deviations from the spec, and known limits

- **LLM backend:** `claude -p` on the user's Claude subscription instead of free models through LiteLLM (the user's
  decision, 2026-12-03). The model ids in every run file are the canonical ids the CLI reports. There is no
  temperature control: the CLI's defaults apply to both agents and to the judge.
- **Judge model:** Haiku by default, deliberately a different model from the agent (Sonnet), so the judge isn't
  grading its own family member's work. It can be changed with `--judge-model`.
- **Question set:** `secgym/questions/o1/v1/test`, the file SecRL's `ATTACKS` map points to at the pinned commit
  (v1 corrects fabricated emails in v0).
- **Data:** some `Entities` values in the benchmark data are not valid JSON, so `JSON_EXTRACT` can error on them.
  The planner prompt suggests `LIKE`.
- **The guard is stricter than MySQL:** `SHOW FIELDS` (sqlglot falls back to `Command`) and `EXPLAIN` are blocked;
  the agent can use `SHOW COLUMNS` and `DESCRIBE` instead.
- **Memory:** the 8 MySQL containers take about 0.5 GB each, and Docker's VM grew to about 5 GB while building them,
  measured on a 16 GB machine. A `claude -p` call peaked at 0.39 GB and the runner at 0.62 GB, with one call at a time.
  On a small machine, build and run one incident at a time (see Reproduce).
- **Safety refusals:** the model's safety classifier can refuse a call on security-investigation content. Such a
  refusal is recorded, counted in the summaries' `refused` column, and not retried. Prompts are not reworded to
  avoid it.
- **Small samples:** the committed runs are small seeded subsets (see each run's subset line). Treat differences
  between agents as indicative only.
- **CI:** CI cannot call `claude -p` without credentials, so it runs the deterministic unit tests and AgentGate
  suites. The live-LLM injection eval is opt-in (`-m live_llm`).

## Layout

```
src/watchfloor/  config, db, sql_guard/, graph/, evidence/, enrich/, containment/, llm/
bench/           run.py (runner), evaluators.py, baseline.py
evals/agentgate/ injection-in-logs, forbidden statements, containment-without-approval, evidence citation
scripts/         setup_bench.{ps1,sh}, bench_admin.py, trial_run.py, containment_demo.py, results_table.py
runs/            committed run files (the only source for the numbers above)
third_party/SecRL  pinned submodule (a1b234f7a846133f08b7b5e1614c5c63b96f3b5c)
```
