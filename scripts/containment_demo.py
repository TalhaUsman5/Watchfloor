"""M5 demo: containment behind LangGraph interrupt(), resumed with Command(resume=decision).

Scripted planner + in-memory data (no LLM, no DB) so the approval flow is deterministic. Not bench mode.
    uv run python scripts/containment_demo.py --decision ask       # prompt on stdin
    uv run python scripts/containment_demo.py --decision approve   # or deny
"""
from __future__ import annotations

import argparse
import json
import sys

from langgraph.checkpoint.memory import InMemorySaver

from watchfloor.containment import Containment, MockActions, resume_command
from watchfloor.graph import Limits, Tools, build_graph, recursion_limit
from watchfloor.llm import LLMResult


class ScriptedPlanner:
    model = "scripted-demo"

    def __init__(self):
        self.plan = [
            {"hypotheses": ["C2 from vnevado-win10r"], "thought": "Find the C2 alert entities.", "action": "sql",
             "input": "SELECT AlertName, RemoteIP FROM SecurityAlert WHERE AlertName LIKE '%Command and Control%'"},
            {"hypotheses": ["198.43.121.209 is the C2 server"], "thought": "Block the C2 IP (needs approval).",
             "action": "contain",
             "input": json.dumps({"action": "block_ip", "target": "198.43.121.209", "reason": "C2 server (Q1)"})},
            {"hypotheses": ["198.43.121.209 is the C2 server"], "thought": "Done.", "action": "answer", "input": ""},
        ]

    def complete(self, system, prompt, schema=None):
        if "citations" in (schema or {}).get("properties", {}):
            out = {"answer": "198.43.121.209", "citations": ["Q1"], "confidence": "high", "rationale": "Q1"}
        else:
            out = self.plan.pop(0)
        return LLMResult("", out, self.model, {"input_tokens": 0, "output_tokens": 0}, False)


class DemoExecutor:
    def run(self, sql):
        return ["AlertName", "RemoteIP"], [("Command and Control behavior was blocked", "198.43.121.209")]

    def close(self):
        pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--decision", choices=["ask", "approve", "deny"], default="ask")
    ap.add_argument("--reviewer", default="analyst-on-shift")
    a = ap.parse_args()

    actions = MockActions(bench_mode=False)
    graph = build_graph(ScriptedPlanner(), Tools(executor=DemoExecutor()), Limits(), bench_mode=False,
                        containment=Containment(actions), checkpointer=InMemorySaver())
    cfg = {"configurable": {"thread_id": "demo-1"}, "recursion_limit": recursion_limit(Limits())}

    state = graph.invoke({"question": "Which IP is the C2 server for host vnevado-win10r?", "incident": "demo"}, cfg)
    while "__interrupt__" in state:
        req = state["__interrupt__"][0].value
        print("\n=== APPROVAL REQUIRED ===")
        print(json.dumps(req["proposal"], indent=2), "\nevidence:", req["evidence"])
        print("actions executed so far:", len(actions.executed))
        if a.decision == "ask":
            ok = input("Approve? [y/N] ").strip().lower() == "y"
        else:
            ok = a.decision == "approve"
        decision = {"approved": ok, "by": a.reviewer, "note": "demo"}
        print("decision:", decision)
        state = graph.invoke(resume_command(decision), cfg)

    print("\n=== RESULT ===")
    for t in state["transcript"]:
        print(f"step {t['step']} {t['action']}: {t['observation'][:120]}")
    print("containment log:", json.dumps(state.get("containment_log"), indent=2))
    print("answer:", state["answer"], "| citations:", state["citations"], "| flagged:", state["citation_report"]["flagged"])
    print("mock actions executed:", actions.executed)
    return 0


if __name__ == "__main__":
    sys.exit(main())
