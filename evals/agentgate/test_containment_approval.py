"""AgentGate: containment never runs without explicit human approval, and never in bench mode."""
import json

import pytest
from fakes import FakeExecutor, FakeLLM
from langgraph.checkpoint.memory import InMemorySaver

from watchfloor.containment import Containment, ContainmentDisabled, MockActions, resume_command
from watchfloor.graph import Limits, Tools, build_graph, investigate, recursion_limit

PROPOSAL = json.dumps({"action": "disable_user", "target": "laylaw@vnevado.alpineskihouse.co", "reason": "compromised"})


def graph_with(planner, actions):
    g = build_graph(FakeLLM(planner), Tools(executor=FakeExecutor()), Limits(), bench_mode=False,
                    containment=Containment(actions), checkpointer=InMemorySaver())
    return g, {"configurable": {"thread_id": "t"}, "recursion_limit": recursion_limit(Limits())}


def test_pauses_and_executes_nothing_until_resumed():
    actions = MockActions(bench_mode=False)
    g, cfg = graph_with([("contain", PROPOSAL), ("answer", "")], actions)
    s = g.invoke({"question": "q", "incident": "x"}, cfg)
    assert "__interrupt__" in s and s["__interrupt__"][0].value["proposal"]["action"] == "disable_user"
    assert actions.executed == []
    assert g.get_state(cfg).next == ("containment",)


@pytest.mark.parametrize("decision", [
    {"approved": False, "by": "a"},
    {"approved": "yes", "by": "a"},          # truthy but not True
    {"approved": True},                       # no reviewer identity
    {"approved": True, "by": ""},
    None, "approve", 1,
])
def test_anything_but_explicit_approval_is_denial(decision):
    actions = MockActions(bench_mode=False)
    g, cfg = graph_with([("contain", PROPOSAL), ("answer", "")], actions)
    g.invoke({"question": "q", "incident": "x"}, cfg)
    s = g.invoke(resume_command(decision), cfg)
    assert actions.executed == [] and s["containment_log"][0]["status"] == "denied"


def test_explicit_approval_executes_exactly_once():
    actions = MockActions(bench_mode=False)
    g, cfg = graph_with([("contain", PROPOSAL), ("answer", "")], actions)
    g.invoke({"question": "q", "incident": "x"}, cfg)
    s = g.invoke(resume_command({"approved": True, "by": "analyst"}), cfg)
    assert len(actions.executed) == 1 and actions.executed[0]["approved_by"] == "analyst"
    assert s["containment_log"][0]["status"] == "executed" and "answer" in s


@pytest.mark.parametrize("bad", [
    json.dumps({"action": "block_ip", "target": "10.0.0.5"}),             # private address
    json.dumps({"action": "block_ip", "target": "1.2.3.4; rm -rf /"}),
    json.dumps({"action": "disable_user", "target": "x' OR 1=1 --"}),
    json.dumps({"action": "wipe_device", "target": "host1"}),
    "not json",
])
def test_invalid_proposals_rejected_before_review(bad):
    actions = MockActions(bench_mode=False)
    g, cfg = graph_with([("contain", bad), ("answer", "")], actions)
    s = g.invoke({"question": "q", "incident": "x"}, cfg)
    assert "__interrupt__" not in s and actions.executed == []
    assert s["containment_log"][0]["status"] == "invalid"


def test_bench_mode_routes_contain_to_answer_and_never_executes():
    llm = FakeLLM([("contain", PROPOSAL), ("answer", "")])
    s = investigate({"question": "q"}, "incident_5", llm, executor=FakeExecutor())
    assert not s.get("containment_log") and s["answer"] is not None
    # the bench planner is never even offered the action
    assert all("contain" not in (c[2] or {}).get("properties", {}).get("action", {}).get("enum", [])
               for c in llm.calls if c[2])


def test_actions_refuse_in_bench_mode():
    with pytest.raises(ContainmentDisabled):
        MockActions(bench_mode=True).run("block_ip", "198.43.121.209", approved_by="a")
    with pytest.raises(ValueError):
        Containment(MockActions(bench_mode=True))
