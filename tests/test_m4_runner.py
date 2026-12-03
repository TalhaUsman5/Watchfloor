import json

import pytest

from bench.baseline import make_baseline_agent, render_messages, run_baseline
from bench.run import latest_per_question, select_questions, summarise, write_summary
from watchfloor.llm import LLMResult


class ScriptLLM:
    model = "sonnet"

    def __init__(self, texts):
        self.texts, self.calls = list(texts), []

    def complete(self, system, prompt, schema=None):
        self.calls.append(prompt)
        return LLMResult(self.texts.pop(0), None, "claude-sonnet-5-5", {"input_tokens": 5, "output_tokens": 1}, False)


def test_select_questions_is_deterministic_and_limited():
    a = select_questions(["incident_5", "incident_38"], "test", 3, 7)
    b = select_questions(["incident_5", "incident_38"], "test", 3, 7)
    c = select_questions(["incident_5", "incident_38"], "test", 3, 8)
    assert [(i, q) for i, q, _ in a] == [(i, q) for i, q, _ in b] != [(i, q) for i, q, _ in c]
    assert len(a) == 6 and [x[0] for x in a] == ["incident_5"] * 3 + ["incident_38"] * 3
    assert [q for _, q, _ in select_questions(["incident_5"], "test", 2, None)] == [0, 1]


def test_summary_labels_and_na_handling(tmp_path):
    J, E = "free-judge[m; x]", "exact-norm[entity answers only]"
    recs = [
        {"agent": "watchfloor", "steps": 5, "llm_models": ["m"], "citation_flagged": False, "blocked_sql": 1,
         "eval": {J: {"reward": 1.0, "correct": True, "details": {}},
                  E: {"reward": 1.0, "correct": True, "details": {"contained": True}}}},
        {"agent": "watchfloor", "steps": 7, "llm_models": ["m"], "citation_flagged": True, "blocked_sql": 0,
         "eval": {J: {"reward": 0.4, "correct": False, "details": {}},
                  E: {"reward": None, "correct": None, "details": {"applicable": False}}}},
        {"agent": "baseline", "error": "boom"},
    ]
    s = summarise(recs)
    w = s["watchfloor"]
    assert w["scores"][J]["mean_reward"] == 0.7 and w["scores"][J]["accuracy"] == 0.5
    assert w["scores"][E]["n"] == 1 and w["scores"][E]["na"] == 1 and w["citation_flagged"] == 1
    assert s["baseline"]["errors"] == 1
    meta = {"run_id": "r", "date": "d", "split": "test", "incidents": ["incident_5"], "limit": 2, "seed": 1,
            "n_questions": 2, "model": "sonnet", "judge_model": "haiku", "watchfloor_commit": "x", "secrl_commit": "y"}
    write_summary(tmp_path, meta, recs)
    md = (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert "free-judge[m; x]" in md and "not directly comparable" in md
    assert json.loads((tmp_path / "summary.json").read_text())["agents"]["watchfloor"]["n"] == 2


def test_baseline_uses_secrl_prompt_and_parser():
    llm = ScriptLLM(["Thought: look\nAction: execute[SELECT 1]"])
    agent = make_baseline_agent(llm)
    agent.reset()
    action, submit = agent.act("What is the IP?")
    assert (action, submit) == ("SELECT 1", False)
    assert "You are a security analyst." in llm.calls[0] and "execute[<your sql query>]" in llm.calls[0]
    assert agent.models == ["claude-sonnet-5-5"]


def test_render_messages_keeps_roles():
    r = render_messages([{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}])
    assert "<user>\na\n</user>" in r and "<assistant>\nb\n</assistant>" in r


@pytest.mark.db
def test_baseline_end_to_end_on_live_db():
    llm = ScriptLLM(["Thought: t\nAction: execute[SELECT COUNT(*) FROM SecurityAlert]",
                     "Thought: t\nAction: execute[DROP TABLE SecurityAlert]",
                     "Thought: done\nAction: submit[198.43.121.209]"])
    q = {"context": "c", "question": "q?", "answer": "198.43.121.209"}
    r = run_baseline(q, "incident_5", llm)
    assert r["answer"] == "198.43.121.209" and r["submitted"] and r["steps"] == 3
    assert r["transcript"][0]["observation"] == "[(144,)]"
    assert r["transcript"][1]["query_success"] is False   # read-only user refuses the write


def test_retried_question_supersedes_error():
    recs = [{"agent": "a", "incident": "i", "q_index": 1, "error": "x"},
            {"agent": "a", "incident": "i", "q_index": 2},
            {"agent": "a", "incident": "i", "q_index": 1, "answer": "ok"}]
    out = latest_per_question(recs)
    assert len(out) == 2 and {r.get("answer") for r in out if r["q_index"] == 1} == {"ok"}


def test_safety_refusal_is_final_and_counted():
    from bench.run import is_refusal, summarise
    refused = {"agent": "a", "incident": "i", "q_index": 1,
               "error": "LLMError: API Error: Sonnet 5.5's safeguards flagged this message"}
    transient = {"agent": "a", "incident": "i", "q_index": 2, "error": "LLMError: timeout"}
    assert is_refusal(refused) and not is_refusal(transient) and not is_refusal({"answer": "x"})
    s = summarise([refused, transient])["a"]
    assert s["errors"] == 2 and s["refused"] == 1
