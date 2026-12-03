"""M3 trial: run the agent on the first N test questions of one incident and write a run file.

No scoring here (that is M4); the run file records the answer next to the golden answer.
Usage: uv run python scripts/trial_run.py --incident incident_5 --n 2 --model sonnet
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys

from watchfloor import config
from watchfloor.graph import Limits, investigate
from watchfloor.llm import ClaudeCLI


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--incident", default="incident_5")
    ap.add_argument("--n", type=int, default=2)
    ap.add_argument("--model", default="sonnet")
    a = ap.parse_args()

    qs = json.loads(config.INCIDENTS[a.incident].qa_file("test").read_text(encoding="utf-8"))[: a.n]
    llm = ClaudeCLI(model=a.model)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    out = config.REPO_ROOT / "runs" / f"trial_{a.incident}_{a.model}_{stamp}.jsonl"
    out.parent.mkdir(exist_ok=True)
    for i, q in enumerate(qs):
        s = investigate(q, a.incident, llm, limits=Limits(), blocked_log=out.with_suffix(".blocked.jsonl"),
                        on_step=lambda e: print(f"  step {e['step']:>2} {e['action']:<6} {e['input'][:110]!r}"))
        rec = {"run": out.name, "date": dt.date.today().isoformat(), "incident": a.incident, "q_index": i,
               "question": q["question"], "golden": q["answer"], "answer": s.get("answer"),
               "citations": s.get("citations"), "citation_report": s.get("citation_report"),
               "confidence": s.get("confidence"), "steps": s.get("steps"), "stop_reason": s.get("stop_reason"),
               "llm_calls": s.get("llm_calls"), "llm_models": s.get("llm_models"), "tokens_in": s.get("tokens_in"),
               "tokens_out": s.get("tokens_out"), "wall_s": s.get("wall_s"), "blocked_sql": len(s.get("blocked_sql", [])),
               "findings": s.get("findings"), "transcript": s.get("transcript"), "hypotheses": s.get("hypotheses")}
        with out.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
        print(f"[{i}] golden={q['answer']!r} answer={s.get('answer')!r} cites={s.get('citations')} "
              f"flagged={s['citation_report']['flagged']} steps={s.get('steps')} models={s.get('llm_models')}")
    print(f"run file: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
