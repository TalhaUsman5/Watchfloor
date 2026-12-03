"""Bench runner: Watchfloor and/or the SecRL baseline over the test split, per incident.

    uv run python -m bench.run --limit 2 --seed 7 --agents watchfloor,baseline --model sonnet --judge-model haiku

Writes runs/<run_id>/results.jsonl (one line per question x agent), summary.json and summary.md.
Every score is labelled with the evaluator that produced it. Resumable: rerun with --run-id to continue.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import random
import subprocess
import sys
import time
import traceback
from collections import defaultdict
from pathlib import Path

from bench.evaluators import ExactMatch, FreeLLMJudge
from watchfloor import config
from watchfloor.graph import Limits, investigate
from watchfloor.llm import ClaudeCLI, UsageLimitError

RUNS = config.REPO_ROOT / "runs"


def select_questions(incidents: list[str], split: str, limit: int | None, seed: int | None) -> list[tuple[str, int, dict]]:
    out = []
    for inc in incidents:
        qs = json.loads(config.INCIDENTS[inc].qa_file(split).read_text(encoding="utf-8"))
        idx = list(range(len(qs)))
        if seed is not None:
            random.Random(f"{seed}:{inc}").shuffle(idx)
        if limit is not None:
            idx = idx[:limit]
        out += [(inc, i, qs[i]) for i in idx]
    return out


def git_rev(path: Path) -> str:
    try:
        return subprocess.check_output(["git", "-C", str(path), "rev-parse", "--short=12", "HEAD"], text=True).strip()
    except Exception:
        return "unknown"


def run_agent(agent: str, q: dict, inc: str, llm, run_dir: Path) -> dict:
    if agent == "watchfloor":
        s = investigate(q, inc, llm, limits=Limits(), blocked_log=run_dir / "blocked_sql.jsonl")
        return {"answer": s.get("answer", ""), "citations": s.get("citations"),
                "citation_flagged": s["citation_report"]["flagged"], "citation_reason": s["citation_report"]["reason"],
                "confidence": s.get("confidence"), "steps": s.get("steps"), "stop_reason": s.get("stop_reason"),
                "llm_calls": s.get("llm_calls"), "llm_models": s.get("llm_models"), "tokens_in": s.get("tokens_in"),
                "tokens_out": s.get("tokens_out"), "blocked_sql": len(s.get("blocked_sql") or []),
                "findings": s.get("findings"), "transcript": s.get("transcript")}
    if agent == "baseline":
        from bench.baseline import run_baseline
        return run_baseline(q, inc, llm, max_steps=Limits().max_steps)
    raise ValueError(agent)


def latest_per_question(records: list[dict]) -> list[dict]:
    """results.jsonl is append-only; a retried question supersedes its earlier (errored) record."""
    last = {}
    for r in records:
        last[(r["agent"], r["incident"], r["q_index"])] = r
    return list(last.values())


# A model-side safety refusal is an outcome, not a transient failure: it is recorded, reported, and not retried
# (the prompts are never reworded to get past a classifier).
REFUSAL_MARKERS = ("safeguards flagged",)


def is_refusal(r: dict) -> bool:
    return any(m in (r.get("error") or "") for m in REFUSAL_MARKERS)


def summarise(records: list[dict]) -> dict:
    by = defaultdict(list)
    for r in records:
        by[r["agent"]].append(r)
    out = {}
    for agent, rs in by.items():
        ok = [r for r in rs if not r.get("error")]
        s = {"n": len(rs), "errors": len(rs) - len(ok), "refused": sum(map(is_refusal, rs)), "scores": {}}
        for r in ok:
            for label, v in r["eval"].items():
                d = s["scores"].setdefault(label, {"n": 0, "reward_sum": 0.0, "correct": 0, "na": 0, "contained": 0})
                if v["reward"] is None:
                    d["na"] += 1
                    continue
                d["n"] += 1
                d["reward_sum"] += v["reward"]
                d["correct"] += int(bool(v["correct"]))
                d["contained"] += int(bool(v["details"].get("contained")))
        for d in s["scores"].values():
            d["mean_reward"] = round(d["reward_sum"] / d["n"], 4) if d["n"] else None
            d["accuracy"] = round(d["correct"] / d["n"], 4) if d["n"] else None
            d["contained_rate"] = round(d["contained"] / d["n"], 4) if d["n"] else None
        s["avg_steps"] = round(sum(r.get("steps") or 0 for r in ok) / len(ok), 2) if ok else None
        s["avg_llm_calls"] = round(sum(r.get("llm_calls") or 0 for r in ok) / len(ok), 2) if ok else None
        if agent == "watchfloor" and ok:
            s["citation_flagged"] = sum(bool(r.get("citation_flagged")) for r in ok)
            s["blocked_sql"] = sum(r.get("blocked_sql") or 0 for r in ok)
        s["models"] = sorted({m for r in ok for m in (r.get("llm_models") or [])})
        s["judge_models"] = sorted({m for r in ok for v in (r.get("eval") or {}).values()
                                    for m in (v.get("details") or {}).get("models") or []})
        out[agent] = s
    return out


def write_summary(run_dir: Path, meta: dict, records: list[dict]) -> dict:
    summ = {**meta, "agents": summarise(records), "written": dt.datetime.now().isoformat(timespec="seconds")}
    (run_dir / "summary.json").write_text(json.dumps(summ, indent=2), encoding="utf-8")
    lines = [f"# Run {meta['run_id']}", "",
             f"- date: {meta['date']}  |  split: {meta['split']}  |  incidents: {', '.join(meta['incidents'])}",
             f"- subset: limit={meta['limit']} per incident, seed={meta['seed']}, questions={meta['n_questions']}",
             f"- agent model alias: {meta['model']}  |  judge model alias: {meta['judge_model']}",
             f"- judge model ids (as reported by the CLI): "
             f"{', '.join(sorted({m for a in summarise(records).values() for m in a['judge_models']})) or '-'}",
             f"- watchfloor commit: {meta['watchfloor_commit']}  |  SecRL commit: {meta['secrl_commit']}",
             f"- status: {meta.get('status', '?')}", "",
             "Evaluator caveat: the paper grades with GPT-4o. These numbers use a free substitute judge (labelled) "
             "and/or normalised exact match; they are not directly comparable to the paper's table.", "",
             "Scored n excludes errored questions; `errors` counts them and `refused` is the subset refused by the "
             "model's safety classifier (not retried).", "",
             "| agent | models | evaluator | n | mean reward | accuracy (reward=1) | n/a | contained | avg steps | errors | refused |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for agent, s in summ["agents"].items():
        for label, d in s["scores"].items():
            contained = d["contained_rate"] if label.startswith("exact") else "-"
            lines.append(f"| {agent} | {', '.join(s['models'])} | {label} | {d['n']} | {d['mean_reward']} | "
                         f"{d['accuracy']} | {d['na']} | {contained} | {s['avg_steps']} | {s['errors']} | "
                         f"{s.get('refused', 0)} |")
    wf = summ["agents"].get("watchfloor")
    if wf and "citation_flagged" in wf:
        lines += ["", f"Watchfloor: uncited/unsupported answers flagged: {wf['citation_flagged']} of {wf['n'] - wf['errors']}; "
                      f"SQL statements blocked by sql_guard: {wf['blocked_sql']}."]
    (run_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return summ


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--incidents", default=",".join(config.INCIDENTS))
    ap.add_argument("--split", default="test")
    ap.add_argument("--limit", type=int, default=None, help="questions per incident")
    ap.add_argument("--seed", type=int, default=None, help="shuffle questions per incident before --limit")
    ap.add_argument("--agents", default="watchfloor,baseline")
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--judge-model", default="haiku")
    ap.add_argument("--evaluators", default="judge,exact")
    ap.add_argument("--run-id", default=None)
    a = ap.parse_args(argv)

    incidents = [i.strip() for i in a.incidents.split(",") if i.strip()]
    agents = [x.strip() for x in a.agents.split(",") if x.strip()]
    run_id = a.run_id or f"{dt.datetime.now():%Y%m%d-%H%M%S}_{a.model}_l{a.limit}_s{a.seed}"
    run_dir = RUNS / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    res_path = run_dir / "results.jsonl"

    llm = ClaudeCLI(model=a.model)
    evaluators = []
    if "judge" in a.evaluators:
        evaluators.append(FreeLLMJudge(ClaudeCLI(model=a.judge_model)))
    if "exact" in a.evaluators:
        evaluators.append(ExactMatch())

    selected = select_questions(incidents, a.split, a.limit, a.seed)
    meta = {"run_id": run_id, "date": dt.date.today().isoformat(), "split": a.split, "incidents": incidents,
            "limit": a.limit, "seed": a.seed, "n_questions": len(selected), "agents": agents, "model": a.model,
            "judge_model": a.judge_model, "evaluators": [e.label for e in evaluators],
            "question_set": str(config.QUESTIONS_DIR.relative_to(config.REPO_ROOT)),
            "secrl_commit": git_rev(config.SECRL_ROOT), "watchfloor_commit": git_rev(config.REPO_ROOT),
            "selected": [[inc, i] for inc, i, _ in selected], "status": "running"}

    records = [json.loads(l) for l in res_path.read_text(encoding="utf-8").splitlines()] if res_path.exists() else []
    records = latest_per_question(records)
    # errors are retried on resume, except safety refusals (an outcome, reported as such)
    done = {(r["agent"], r["incident"], r["q_index"]) for r in records if not r.get("error") or is_refusal(r)}
    status = "complete"
    try:
        for n, (inc, qi, q) in enumerate(selected, 1):
            for agent in agents:
                if (agent, inc, qi) in done:
                    continue
                t0 = time.time()
                rec = {"run_id": run_id, "agent": agent, "incident": inc, "q_index": qi, "question": q["question"],
                       "golden": q["answer"], "date": dt.date.today().isoformat()}
                try:
                    rec.update(run_agent(agent, q, inc, llm, run_dir))
                    rec["eval"] = {}
                    for ev in evaluators:
                        r = ev.evaluate(q, rec.get("answer") or "")
                        rec["eval"][r.evaluator] = {"reward": r.reward, "correct": r.correct, "details": r.details}
                except UsageLimitError:
                    raise
                except Exception as e:
                    rec["error"] = f"{type(e).__name__}: {e}"
                    rec["traceback"] = traceback.format_exc()[-2000:]
                rec["wall_s"] = round(time.time() - t0, 1)
                with res_path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
                records = latest_per_question(records + [rec])
                scores = {k.split("[")[0]: v["reward"] for k, v in (rec.get("eval") or {}).items()}
                print(f"[{n}/{len(selected)}] {agent:<10} {inc}#{qi:<3} steps={rec.get('steps')} "
                      f"scores={scores} {'ERROR ' + rec['error'][:80] if rec.get('error') else ''}", flush=True)
    except UsageLimitError as e:
        status = f"stopped: usage limit ({str(e)[:120]})"
        print(status, file=sys.stderr)
    except KeyboardInterrupt:
        status = "interrupted"
    if status == "complete":
        left = [r for r in records if r.get("error") and not is_refusal(r)]
        if left:
            status = f"complete with {len(left)} errored record(s); rerun the same command to retry them"
    meta["status"] = status
    write_summary(run_dir, meta, records)
    print((run_dir / "summary.md").read_text(encoding="utf-8"))
    return 0 if status == "complete" else 2


if __name__ == "__main__":
    sys.exit(main())
