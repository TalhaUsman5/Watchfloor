import json

import pytest

from bench.evaluators import ExactMatch, FreeLLMJudge, entity_kind, normalise, secrl_prompts, step_reward
from watchfloor.llm import LLMResult

Q = {"context": "ctx", "question": "Which IP?", "answer": "198.43.121.209",
     "solution": ["step a `x`", "step b `y`", "final `198.43.121.209`"]}


class ScriptLLM:
    model = "judge-model"

    def __init__(self, texts):
        self.texts, self.calls = list(texts), []

    def complete(self, system, prompt, schema=None):
        self.calls.append((system, prompt))
        return LLMResult(self.texts.pop(0), None, "judge-model", {}, False)


def test_prompts_are_verbatim_from_pinned_secrl():
    p = secrl_prompts()
    assert p["FUZZY_ANSWER_CHECK_PROMPT"].startswith("Given a golden answer to a security question")
    assert "Is_Answer_Correct" in p["FUZZY_ANSWER_CHECK_REFLECTION_PROMPT"]
    assert "{question}" in p["EVAL_ANSWER_TEMPLATE"] and "{golden_solution}" in p["EVAL_SOLUTION_TEMPLATE"]


@pytest.mark.parametrize("evals,expected", [
    (["False", "False", "False", "True"], 1 * 0),        # final-step-only correct is skipped (reversed order)
    (["False", "False", "True", "False"], 0.4),
    (["True", "True", "True", "False"], 0.4 + 0.16 + 0.064),
    (["False", "False", "False", "False"], 0.0),
])
def test_step_reward_matches_secrl(evals, expected):
    resp = {f"step_{i}": {"analysis": "", "is_step_correct": e} for i, e in enumerate(evals)}
    assert step_reward(resp) == pytest.approx(expected)


def test_judge_correct_with_reflection():
    llm = ScriptLLM(["Analysis: ok\nIs_Answer_Correct: True", "Reflection: fine\nAnalysis: ok\nIs_Answer_Correct: True"])
    r = FreeLLMJudge(llm).evaluate(Q, "The IP is 198.43.121.209")
    assert r.reward == 1.0 and r.correct and len(llm.calls) == 2
    assert "Golden Answer: 198.43.121.209" in llm.calls[0][1] and "ctx Which IP?" in llm.calls[0][1]
    assert r.evaluator.startswith("free-judge[judge-model")


def test_judge_reflection_overrides_and_step_check_gives_partial():
    steps = {"step_0": {"analysis": "", "is_step_correct": "True"}, "step_1": {"analysis": "", "is_step_correct": "True"},
             "step_2": {"analysis": "", "is_step_correct": "False"}}
    llm = ScriptLLM(["Is_Answer_Correct: True", "Is_Answer_Correct: False",
                     "```json\n" + json.dumps(steps) + "\n```", json.dumps(steps)])
    r = FreeLLMJudge(llm).evaluate(Q, "something else")
    assert r.correct is False and r.reward == pytest.approx(0.4 + 0.16)


def test_judge_format_failure_scores_zero():
    llm = ScriptLLM(["no decision"] * 3)
    r = FreeLLMJudge(llm, step_checking=False).evaluate(Q, "x")
    assert r.reward == 0.0 and r.details["error"] == "judge format failure"


@pytest.mark.parametrize("golden,kind", [
    ("198.43.121.209", "ipv4"), ("vnevado-win10r", "token"), ("notepad.exe", "file"),
    ("S-1-5-21-1840191660-8534830288-125585561-1522", "sid"), ("laylaw@vnevado.alpineskihouse.co", "email"),
    ("https://vectorsandarrows.com/", "domain"), ("The attacker used a phishing email to gain access", None),
])
def test_entity_kind(golden, kind):
    assert entity_kind(golden) == kind


@pytest.mark.parametrize("golden,submitted,exact,contained", [
    ("198.43.121.209", "198.43.121.209", True, True),
    ("198.43.121.209", " `198.43.121.209`. ", True, True),
    ("198.43.121.209", "The IP is 198.43.121.209", False, True),
    ("10.0.0.1", "The IP is 10.0.0.12", False, False),
    ("Notepad.EXE", "notepad.exe", True, True),
    ("http://www.vectorsandarrows.com/", "vectorsandarrows.com", True, True),
    ("vnevado-win11u", "hosts: vnevado-win10s, vnevado-win11u", False, True),
])
def test_exact_match(golden, submitted, exact, contained):
    r = ExactMatch().evaluate({"answer": golden}, submitted)
    assert r.details["exact"] is exact and r.details["contained"] is contained and r.reward == float(exact)


def test_exact_match_not_applicable_to_free_text():
    r = ExactMatch().evaluate({"answer": "It was a phishing email leading to credential theft"}, "phishing")
    assert r.reward is None and r.details["applicable"] is False


def test_normalise():
    assert normalise(" 'HTTPS://www.X.com/' ") == "x.com"
