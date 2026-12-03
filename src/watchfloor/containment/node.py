"""Human-in-the-loop containment node.

The planner proposes {"action", "target", "reason"}; the node pauses the graph with LangGraph interrupt() and
waits for a human decision, passed back with Command(resume={"approved": bool, "by": str, "note": str}).
Nothing runs without an explicit approval. A malformed or unknown decision counts as a denial.
"""
from __future__ import annotations

import json

from langgraph.types import Command, interrupt

from watchfloor.containment.actions import ACTIONS, MockActions, validate_target


def resume_command(decision) -> Command:
    """Build the resume Command. Anything that is not a dict becomes an explicit denial
    (LangGraph cannot resume with None, and a missing decision must never mean approval)."""
    if not isinstance(decision, dict):
        decision = {"approved": False, "by": "", "note": f"invalid decision: {str(decision)[:100]}"}
    return Command(resume=decision)


def parse_proposal(raw: str) -> tuple[dict | None, str | None]:
    try:
        d = json.loads(raw) if isinstance(raw, str) else dict(raw)
    except (ValueError, TypeError):
        return None, "proposal must be JSON: {\"action\", \"target\", \"reason\"}"
    if not isinstance(d, dict):
        return None, "proposal must be a JSON object"
    action, target = str(d.get("action", "")), str(d.get("target", "")).strip()
    if action not in ACTIONS:
        return None, f"action must be one of {ACTIONS}"
    err = validate_target(action, target)
    if err:
        return None, err
    return {"action": action, "target": target, "reason": str(d.get("reason", ""))[:500]}, None


class Containment:
    def __init__(self, actions: MockActions):
        if actions.bench_mode:
            raise ValueError("Containment node needs MockActions(bench_mode=False)")
        self.actions = actions

    def node(self, state) -> dict:
        na = state["next_action"]
        steps = state.get("steps", 0) + 1
        proposal, err = parse_proposal(na.get("input", ""))
        if err:
            obs, log = f"Containment proposal rejected before review: {err}", {"status": "invalid", "error": err}
        else:
            decision = interrupt({"type": "containment_approval", "proposal": proposal,
                                  "evidence": [f["query_id"] for f in (state.get("findings") or [])],
                                  "question": state.get("question", "")[:500]})
            approved = isinstance(decision, dict) and decision.get("approved") is True and bool(decision.get("by"))
            if approved:
                res = self.actions.run(proposal["action"], proposal["target"], approved_by=str(decision["by"]),
                                       reason=proposal["reason"])
                status = "executed" if res.get("ok") else "failed"
                obs = f"Containment {status}: {res.get('effect') or res.get('error')}"
            else:
                status = "denied"
                obs = f"Containment denied by reviewer: {(decision or {}).get('note', '') if isinstance(decision, dict) else ''}"
            log = {"status": status, "proposal": proposal,
                   "decision": decision if isinstance(decision, dict) else {"raw": str(decision)[:200]}}
        entry = {"step": steps, "action": "contain", "input": na.get("input", ""), "thought": na.get("thought", ""),
                 "observation": obs, "query_id": None}
        return {"steps": steps, "transcript": [entry], "containment_log": [log]}
