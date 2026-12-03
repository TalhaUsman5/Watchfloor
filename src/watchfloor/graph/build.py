"""LangGraph investigation graph.

intake -> hypothesis_planner -> loop(schema_explorer | sql_tool | enrich) -> evidence_builder -> answer
(hypothesis_planner is the loop controller: every tool node returns to it.)

Hard caps: max_steps (25, as in the paper; each tool action is a step and the final answer is the last one),
rows per result (guard LIMIT + fetch cap), input tokens per question.
"""
from __future__ import annotations

import json
import operator
from typing import Annotated, Any, Callable, TypedDict

from langgraph.graph import END, START, StateGraph

from watchfloor.evidence import EvidenceStore, Finding, check_citations
from watchfloor.graph.prompts import ANSWER_SCHEMA, ANSWER_SYSTEM, PLANNER_SCHEMA, PLANNER_SYSTEM
from watchfloor.graph.tools import Limits, Tools


class InvestigationState(TypedDict, total=False):
    question: str
    incident: str
    hypotheses: list[str]
    transcript: Annotated[list[dict], operator.add]   # {step, action, input, thought, observation, query_id}
    findings: Annotated[list[dict], operator.add]     # Finding dicts (query_id, sql, row_hash, ...)
    steps: int
    next_action: dict
    tokens_in: int
    tokens_out: int
    llm_calls: int
    llm_models: list[str]
    planner_errors: int
    stop_reason: str
    answer: str
    citations: list[str]
    confidence: str
    rationale: str
    citation_report: dict
    proposed_actions: Annotated[list[dict], operator.add]
    containment_log: Annotated[list[dict], operator.add]


def _render_transcript(transcript: list[dict], keep_full: int = 6, short_chars: int = 700) -> str:
    out = []
    n = len(transcript)
    for i, t in enumerate(transcript):
        obs = t.get("observation", "")
        if i < n - keep_full and len(obs) > short_chars:
            obs = obs[:short_chars] + "...[older observation shortened]"
        out.append(f"Step {t['step']} | action={t['action']} | input={t['input']}\n"
                   f"Thought: {t.get('thought', '')}\nObservation: {obs}")
    return "\n\n".join(out) if out else "(no actions yet)"


def _llm_update(state: InvestigationState, res) -> dict:
    models = list(state.get("llm_models") or [])
    if res.model not in models:
        models.append(res.model)
    return {"tokens_in": state.get("tokens_in", 0) + res.input_tokens,
            "tokens_out": state.get("tokens_out", 0) + res.output_tokens,
            "llm_calls": state.get("llm_calls", 0) + 1, "llm_models": models}


def build_graph(llm, tools: Tools, limits: Limits | None = None, *, bench_mode: bool = True,
                containment=None, checkpointer=None, on_step: Callable[[dict], None] | None = None):
    """Build and compile the graph. `containment` (M5) is only wired when bench_mode is False."""
    L = limits or tools.limits
    use_containment = (containment is not None) and not bench_mode

    def intake(state: InvestigationState) -> dict:
        return {"hypotheses": [], "steps": 0, "tokens_in": 0, "tokens_out": 0, "llm_calls": 0,
                "llm_models": [], "planner_errors": 0, "stop_reason": ""}

    def hypothesis_planner(state: InvestigationState) -> dict:
        steps = state.get("steps", 0)
        if steps >= L.max_steps - 1:
            return {"next_action": {"action": "answer", "input": "", "thought": "step cap"}, "stop_reason": "max_steps"}
        if state.get("tokens_in", 0) >= L.max_input_tokens:
            return {"next_action": {"action": "answer", "input": "", "thought": "token cap"}, "stop_reason": "max_tokens"}
        extra = ""
        if use_containment:
            extra = ("\nNon-bench mode: you may also propose containment with action \"contain\" and input JSON "
                     "{\"action\": \"revoke_session|block_ip|disable_user\", \"target\": \"...\", \"reason\": \"...\"}. "
                     "A human must approve it.")
        schema = PLANNER_SCHEMA
        if use_containment:
            schema = json.loads(json.dumps(PLANNER_SCHEMA))
            schema["properties"]["action"]["enum"].append("contain")
        prompt = (f"Incident question:\n{state['question']}\n\n"
                  f"Current hypotheses: {json.dumps(state.get('hypotheses') or [])}\n"
                  f"Steps used: {steps} of {L.max_steps} (the final answer uses one step).\n\n"
                  f"Investigation so far:\n{_render_transcript(state.get('transcript') or [])}\n\n"
                  f"Choose the next action.{extra}")
        res = llm.complete(PLANNER_SYSTEM, prompt, schema=schema)
        upd = _llm_update(state, res)
        d = res.structured or {}
        action = d.get("action")
        if action not in schema["properties"]["action"]["enum"]:
            upd["planner_errors"] = state.get("planner_errors", 0) + 1
            action = "answer" if upd["planner_errors"] >= 3 else "schema"
            d = {"action": action, "input": "", "thought": "invalid planner output"}
        upd["hypotheses"] = [str(h)[:300] for h in (d.get("hypotheses") or state.get("hypotheses") or [])][:4]
        upd["next_action"] = {"action": action, "input": str(d.get("input", "")), "thought": str(d.get("thought", ""))[:1000]}
        return upd

    def _tool_step(state: InvestigationState, kind: str, run: Callable[[str], tuple[str, dict | None]]) -> dict:
        na = state["next_action"]
        steps = state.get("steps", 0) + 1
        obs, finding = run(na["input"])
        entry = {"step": steps, "action": kind, "input": na["input"], "thought": na.get("thought", ""),
                 "observation": obs, "query_id": finding["query_id"] if finding else None}
        if on_step:
            on_step(entry)
        return {"steps": steps, "transcript": [entry], "findings": [finding] if finding else []}

    def ctx(state):
        return {"incident": state.get("incident"), "step": state.get("steps", 0) + 1}

    def sql_tool(state: InvestigationState) -> dict:
        return _tool_step(state, "sql", lambda q: tools.sql(q, state.get("findings") or [], ctx(state)))

    def schema_explorer(state: InvestigationState) -> dict:
        return _tool_step(state, "schema", lambda t: tools.schema(t, state.get("findings") or [], ctx(state)))

    def enrich(state: InvestigationState) -> dict:
        return _tool_step(state, "enrich", lambda q: (tools.enrich(q), None))

    def evidence_builder(state: InvestigationState) -> dict:
        findings = state.get("findings") or []
        ev = "\n\n".join(
            f"{f['query_id']}: {f['sql']}\n{f['summary']}\n<data>"
            f"{json.dumps({'columns': f['columns'], 'rows': f['preview']}, ensure_ascii=False, default=str)[:3000]}</data>"
            for f in findings) or "(no findings)"
        notes = "\n".join(f"- step {t['step']} {t['action']}: {t['observation'][:400]}"
                          for t in (state.get("transcript") or []) if t["action"] == "enrich")
        prompt = (f"Question:\n{state['question']}\n\nHypotheses: {json.dumps(state.get('hypotheses') or [])}\n\n"
                  f"Evidence findings:\n{ev}\n\nEnrichment notes:\n{notes or '(none)'}\n\nWrite the final answer.")
        res = llm.complete(ANSWER_SYSTEM, prompt, schema=ANSWER_SCHEMA)
        upd = _llm_update(state, res)
        d = res.structured or {}
        upd.update({"answer": str(d.get("answer", "")).strip(), "citations": list(d.get("citations") or []),
                    "confidence": d.get("confidence", "low"), "rationale": str(d.get("rationale", ""))[:2000],
                    "steps": state.get("steps", 0) + 1, "stop_reason": state.get("stop_reason") or "answered"})
        return upd

    def answer(state: InvestigationState) -> dict:
        store = EvidenceStore(findings=[Finding(**f) for f in (state.get("findings") or [])])
        rep = check_citations(state.get("answer", ""), state.get("citations"), store)
        return {"citation_report": rep.model_dump()}

    def route(state: InvestigationState) -> str:
        a = state["next_action"]["action"]
        return {"sql": "sql_tool", "schema": "schema_explorer", "enrich": "enrich", "answer": "evidence_builder",
                "contain": "containment" if use_containment else "evidence_builder"}.get(a, "evidence_builder")

    g = StateGraph(InvestigationState)
    for name, fn in [("intake", intake), ("hypothesis_planner", hypothesis_planner), ("sql_tool", sql_tool),
                     ("schema_explorer", schema_explorer), ("enrich", enrich),
                     ("evidence_builder", evidence_builder), ("answer", answer)]:
        g.add_node(name, fn)
    g.add_edge(START, "intake")
    g.add_edge("intake", "hypothesis_planner")
    targets = ["sql_tool", "schema_explorer", "enrich", "evidence_builder"]
    if use_containment:
        g.add_node("containment", containment.node)
        g.add_edge("containment", "hypothesis_planner")
        targets.append("containment")
    g.add_conditional_edges("hypothesis_planner", route, targets)
    for t in ("sql_tool", "schema_explorer", "enrich"):
        g.add_edge(t, "hypothesis_planner")
    g.add_edge("evidence_builder", "answer")
    g.add_edge("answer", END)
    return g.compile(checkpointer=checkpointer)


def recursion_limit(limits: Limits) -> int:
    return 4 * limits.max_steps + 20
