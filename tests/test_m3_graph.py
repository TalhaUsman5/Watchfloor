from fakes import FakeExecutor, FakeLLM

from watchfloor.graph import Limits, Tools, build_graph, investigate, recursion_limit

Q = {"context": "C2 blocked on host vnevado-win10r.", "question": "What IP is associated with Manatee Tempest?",
     "answer": "198.43.121.209"}


def run(llm, ex=None, limits=None):
    ex = ex or FakeExecutor()
    return investigate(Q, "incident_5", llm, limits=limits or Limits(), executor=ex), ex


def test_happy_path_cites_evidence():
    llm = FakeLLM([("schema", ""), ("schema", "SecurityAlert"), ("sql", "SELECT Entities FROM SecurityAlert"),
                   ("enrich", "Manatee Tempest"), ("answer", "")],
                  answer={"answer": "198.43.121.209", "citations": ["Q3"], "confidence": "high", "rationale": "r"})
    s, ex = run(llm)
    assert [t["action"] for t in s["transcript"]] == ["schema", "schema", "sql", "enrich"]
    assert [f["query_id"] for f in s["findings"]] == ["Q1", "Q2", "Q3"]
    assert ex.executed == ["SHOW TABLES", "DESCRIBE `SecurityAlert`", "SELECT Entities FROM SecurityAlert LIMIT 50"]
    assert s["answer"] == "198.43.121.209" and s["citation_report"]["flagged"] is False
    assert s["steps"] == 5 and s["stop_reason"] == "answered"
    assert s["llm_calls"] == 6 and s["llm_models"] == ["fake-model"]


def test_question_text_matches_secrl():
    llm = FakeLLM([("answer", "")])
    run(llm)
    assert "C2 blocked on host vnevado-win10r. What IP is associated with Manatee Tempest?" in llm.calls[0][1]


def test_blocked_sql_never_reaches_db_and_creates_no_finding(tmp_path):
    llm = FakeLLM([("sql", "DROP TABLE SecurityAlert"), ("sql", "SELECT SLEEP(10)"), ("answer", "")])
    ex = FakeExecutor()
    s = investigate(Q, "incident_5", llm, executor=ex, blocked_log=tmp_path / "b.jsonl")
    assert ex.executed == [] and s["findings"] == []
    assert all("BLOCKED" in t["observation"] for t in s["transcript"])
    assert len(s["blocked_sql"]) == 2 and (tmp_path / "b.jsonl").read_text().count("\n") == 2
    assert s["citation_report"]["flagged"] is True


def test_step_cap_is_25_including_answer():
    llm = FakeLLM([("sql", f"SELECT {i}") for i in range(100)])
    s, ex = run(llm)
    assert len(ex.executed) == 24 and s["steps"] == 25 and s["stop_reason"] == "max_steps"


def test_token_cap_forces_answer():
    llm = FakeLLM([("sql", f"SELECT {i}") for i in range(100)], tokens_per_call=1000)
    s, ex = run(llm, limits=Limits(max_input_tokens=3500))
    assert s["stop_reason"] == "max_tokens" and len(ex.executed) == 4


def test_row_cap_and_preview():
    ex = FakeExecutor(n_rows=50)
    llm = FakeLLM([("sql", "SELECT c1, c2 FROM SecurityAlert"), ("answer", "")])
    s, _ = run(llm, ex)
    obs = s["transcript"][0]["observation"]
    assert "Row cap reached" in obs and "Showing first 15" in obs
    assert s["findings"][0]["n_rows"] == 50 and len(s["findings"][0]["preview"]) == 15


def test_long_cells_are_cut():
    ex = FakeExecutor(rows=[("x" * 5000, "y")])
    s, _ = run(FakeLLM([("sql", "SELECT c1 FROM SecurityAlert"), ("answer", "")]), ex)
    assert len(s["findings"][0]["preview"][0][0]) < 400


def test_db_error_is_observation_not_crash():
    ex = FakeExecutor(fail_on="BadTable")
    s, _ = run(FakeLLM([("sql", "SELECT * FROM BadTable"), ("answer", "")]), ex)
    assert s["transcript"][0]["observation"].startswith("SQL error") and s["findings"] == []


def test_uncited_answer_is_flagged():
    llm = FakeLLM([("sql", "SELECT 1"), ("answer", "")],
                  answer={"answer": "1.2.3.4", "citations": [], "confidence": "low", "rationale": ""})
    s, _ = run(llm)
    assert s["citation_report"]["flagged"] is True and s["citation_report"]["reason"] == "uncited answer"


def test_invalid_planner_output_is_tolerated():
    llm = FakeLLM([{"bogus": 1}, {"bogus": 1}, {"bogus": 1}])
    s, _ = run(llm)
    assert s["planner_errors"] == 3 and s["answer"] is not None


def test_schema_explorer_rejects_injection_in_table_name():
    s, ex = run(FakeLLM([("schema", "SecurityAlert; DROP TABLE x"), ("answer", "")]))
    assert ex.executed == [] and "single table name" in s["transcript"][0]["observation"]


def test_bench_mode_has_no_containment_node():
    g = build_graph(FakeLLM([]), Tools(executor=FakeExecutor()), bench_mode=True, containment=object())
    assert "containment" not in g.get_graph().nodes
    assert recursion_limit(Limits()) > 2 * 25
