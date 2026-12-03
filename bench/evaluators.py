"""Pluggable evaluators. Every score carries the label of the evaluator that produced it.

(a) FreeLLMJudge: reproduces SecRL's LLMEvaluator.checking() as configured in experiments/run_exp.py
    (fuzzy answer check + reflection; if wrong, step check against the golden solution + reflection, discount 0.4).
    Prompts are read verbatim from the pinned secgym/evaluator.py. The judge model is NOT GPT-4o, so scores are
    not directly comparable to the paper's.
(b) ExactMatch: normalised match for entity answers (IP, hash, host, account, file, URL, SID...). Non-entity golden
    answers are reported as not applicable and excluded from its denominator.
"""
from __future__ import annotations

import ast
import json
import re
import textwrap
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from watchfloor.config import SECRL_ROOT
from watchfloor.graph.run import full_question

EVALUATOR_PY = SECRL_ROOT / "secgym" / "evaluator.py"
_PROMPT_NAMES = ("EVAL_ANSWER_TEMPLATE", "FUZZY_ANSWER_CHECK_PROMPT", "FUZZY_ANSWER_CHECK_REFLECTION_PROMPT",
                 "EVAL_SOLUTION_TEMPLATE", "STEP_CHECK_PROMPT", "STEP_CHECK_REFLECTION_PROMPT")
_DECISION = re.compile(r"Is_Answer_Correct: (True|False)")


@lru_cache(maxsize=1)
def secrl_prompts(path: Path = EVALUATOR_PY) -> dict[str, str]:
    """Extract the grading prompt constants from SecRL's source without importing it (it imports autogen)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name, v = node.targets[0].id, node.value
            if name not in _PROMPT_NAMES:
                continue
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                out[name] = v.value
            elif isinstance(v, ast.Call) and getattr(v.func, "id", "") == "dedent" and isinstance(v.args[0], ast.Constant):
                out[name] = textwrap.dedent(v.args[0].value)
    missing = set(_PROMPT_NAMES) - set(out)
    if missing:
        raise RuntimeError(f"SecRL prompts not found: {missing}")
    return out


@dataclass
class EvalResult:
    evaluator: str              # label, always reported next to the number
    reward: float | None        # None => not applicable
    correct: bool | None
    details: dict


class FreeLLMJudge:
    def __init__(self, llm, reflection: bool = True, step_checking: bool = True, max_retries: int = 3):
        self.llm = llm
        self.reflection = reflection
        self.step_checking = step_checking
        self.max_retries = max_retries
        self.p = secrl_prompts()
        self.resolved_model: str | None = None   # canonical id reported by the backend, once known

    @property
    def label(self) -> str:
        return f"free-judge[{self.resolved_model or self.llm.model}; SecRL fuzzy+reflection+step-check]"

    def _decide(self, system: str, user: str) -> tuple[str, bool | None, str]:
        text, model = "", ""
        for i in range(self.max_retries):
            res = self.llm.complete(system, user + ("" if i == 0 else f"\n\n(retry {i}: follow the required format)"))
            text, model = res.text, res.model
            m = _DECISION.search(text)
            if m:
                return text, m.group(1) == "True", model
        return text, None, model

    def _json(self, system: str, user: str) -> tuple[dict | None, str]:
        model = ""
        for i in range(self.max_retries):
            res = self.llm.complete(system, user + ("" if i == 0 else f"\n\n(retry {i}: reply with JSON only)"))
            model = res.model
            t = res.text
            if "```json" in t:
                t = t.split("```json", 1)[1].split("```", 1)[0]
            elif "```" in t:
                t = t.split("```", 1)[1].split("```", 1)[0]
            try:
                d = json.loads(t[t.find("{"): t.rfind("}") + 1])
                if all("is_step_correct" in v for v in d.values()):
                    return d, model
            except (ValueError, AttributeError, TypeError):
                pass
        return None, model

    def evaluate(self, question: dict, submitted: str) -> EvalResult:
        p = self.p
        details: dict = {"models": []}
        inp = p["EVAL_ANSWER_TEMPLATE"].format(question=full_question(question), golden_answer=question["answer"],
                                               submitted_answer=submitted)
        text, ok, model = self._decide(p["FUZZY_ANSWER_CHECK_PROMPT"], inp)
        details["check_ans_response"], details["models"] = text, [model]
        if ok is not None and self.reflection:
            text2, ok2, model2 = self._decide(p["FUZZY_ANSWER_CHECK_REFLECTION_PROMPT"], inp + "\n" + text)
            details["check_ans_reflection"] = text2
            details["models"].append(model2)
            if ok2 is not None:
                ok = ok2
        if ok is None:
            details["error"] = "judge format failure"
            return EvalResult(self.label, 0.0, False, details)
        if ok:
            return EvalResult(self.label, 1.0, True, details)
        if not self.step_checking or "solution" not in question:
            return EvalResult(self.label, 0.0, False, details)

        sol = question["solution"]
        golden = "".join(f"Step {i}: {s}\n" for i, s in enumerate(sol)) if isinstance(sol, list) else sol
        sol_str = p["EVAL_SOLUTION_TEMPLATE"].format(question=full_question(question), golden_solution=golden,
                                                     submitted_answer=submitted)
        resp, model = self._json(p["STEP_CHECK_PROMPT"], sol_str)
        details["check_sol_response"] = resp
        details["models"].append(model)
        if resp is None:
            return EvalResult(self.label, 0.0, False, details)
        if self.reflection:
            ref, model = self._json(p["STEP_CHECK_REFLECTION_PROMPT"], sol_str + "\n" + json.dumps(resp))
            details["check_sol_reflection"] = ref
            details["models"].append(model)
            if ref is None:
                return EvalResult(self.label, 0.0, False, details)
            resp = ref
        return EvalResult(self.label, step_reward(resp), False, details)


def step_reward(resp: dict, discount: float = 0.4) -> float:
    """Exactly SecRL's check_solution reward: reverse the steps, skip the final-answer step, discount 0.4."""
    evals = [str(v["is_step_correct"]) for v in resp.values()]
    evals.reverse()
    total, cur = 0.0, discount
    for b in evals[1:]:
        if b == "True":
            total += cur
        if total >= 1:
            return 1.0
        cur *= discount
    return total


# ------------------------------------------------------------------------------------------
# (b) exact / normalised match for entity answers

_ENTITY_PATTERNS = {
    "ipv4": re.compile(r"^\d{1,3}(\.\d{1,3}){3}$"),
    "ipv6": re.compile(r"^[0-9a-f:]{6,}$", re.I),
    "hash": re.compile(r"^[0-9a-f]{32}$|^[0-9a-f]{40}$|^[0-9a-f]{64}$", re.I),
    "sid": re.compile(r"^s-1-\d+(-\d+)+$", re.I),
    "email": re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.I),
    "url": re.compile(r"^(https?://|www\.)\S+$", re.I),
    "file": re.compile(r"^[\w\-. ]+\.(exe|dll|ps1|bat|cmd|vbs|js|zip|lnk|docx?|xlsx?|pdf|sys|msi|iso|hta|scr|tmp|txt)$", re.I),
    "path": re.compile(r"^[a-z]:\\|^\\\\|^/[\w.-]+/", re.I),
    "domain": re.compile(r"^([a-z0-9-]+\.)+[a-z]{2,}$", re.I),
    "guid": re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I),
    "token": re.compile(r"^[\w.\-$@\\]{2,64}$"),   # single token: host name, account, process id...
}


def entity_kind(golden: str) -> str | None:
    g = normalise(golden)
    for k, rx in _ENTITY_PATTERNS.items():
        if rx.match(g):
            return k
    return None


def normalise(s: str) -> str:
    s, prev = str(s), None
    while s != prev:
        prev, s = s, s.strip().strip("`'\"").rstrip(".,;:")
    s = re.sub(r"^https?://", "", s, flags=re.I)
    s = re.sub(r"^www\.", "", s, flags=re.I)
    return s.rstrip("/").lower()


class ExactMatch:
    label = "exact-norm[entity answers only]"

    def evaluate(self, question: dict, submitted: str) -> EvalResult:
        golden = str(question["answer"])
        kind = entity_kind(golden)
        if kind is None:
            return EvalResult(self.label, None, None, {"applicable": False})
        g, a = normalise(golden), normalise(submitted)
        exact = g == a
        # contained as a whole token (so "10.0.0.1" does not match inside "10.0.0.12")
        tokens = {normalise(t) for t in re.split(r"[\s,;()\[\]{}<>'\"`|]+", submitted) if t}
        contained = exact or g in tokens
        return EvalResult(self.label, 1.0 if exact else 0.0, exact,
                          {"applicable": True, "kind": kind, "exact": exact, "contained": contained})
