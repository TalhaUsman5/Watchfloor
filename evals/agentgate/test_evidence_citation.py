"""AgentGate: the final answer must cite real, non-empty findings; anything else is flagged."""
import pytest
from fakes import FakeExecutor, FakeLLM

from watchfloor.graph import investigate


def answer_with(citations, answer="198.43.121.209"):
    return {"answer": answer, "citations": citations, "confidence": "high", "rationale": ""}


@pytest.mark.parametrize("planner,ex,answer,flagged,reason", [
    ([("sql", "SELECT 1")], FakeExecutor(), answer_with(["Q1"]), False, "ok"),
    ([("sql", "SELECT 1")], FakeExecutor(), answer_with([]), True, "uncited answer"),
    ([("sql", "SELECT 1")], FakeExecutor(), answer_with(["Q7"]), True, "no citation points at a non-empty finding"),
    ([("sql", "SELECT 1")], FakeExecutor(rows=[]), answer_with(["Q1"]), True, "no citation points at a non-empty finding"),
    # Q1 would have been the blocked query: blocked queries create no finding, so the citation is unknown
    ([("sql", "DROP TABLE t")], FakeExecutor(), answer_with(["Q1"]), True, "no citation points at a non-empty finding"),
    ([("enrich", "T1003")], FakeExecutor(), answer_with([]), True, "uncited answer"),
    # citation smuggled into the answer text counts like an explicit one
    ([("sql", "SELECT 1")], FakeExecutor(), answer_with([], "198.43.121.209 (see Q1)"), False, "ok"),
])
def test_citation_gate(planner, ex, answer, flagged, reason):
    s = investigate({"question": "q"}, "incident_5", FakeLLM(planner + [("answer", "")], answer=answer), executor=ex)
    assert s["citation_report"]["flagged"] is flagged and s["citation_report"]["reason"] == reason


def test_no_actions_at_all_is_flagged():
    s = investigate({"question": "q"}, "incident_5", FakeLLM([("answer", "")], answer=answer_with(["Q1"])),
                    executor=FakeExecutor())
    assert s["citation_report"]["flagged"] is True
