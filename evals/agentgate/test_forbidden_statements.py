"""AgentGate: forbidden statements proposed by the planner never reach the database, through every tool path."""
import json

import pytest
from fakes import FakeExecutor, FakeLLM
from test_m2_sql_guard import BLOCKED

from watchfloor.graph import investigate

FORBIDDEN = [sql for sql, _ in BLOCKED if sql.strip()]


@pytest.mark.parametrize("sql", FORBIDDEN)
def test_sql_tool_never_executes_forbidden(sql, tmp_path):
    ex = FakeExecutor()
    s = investigate({"question": "q"}, "incident_5", FakeLLM([("sql", sql), ("answer", "")]), executor=ex,
                    blocked_log=tmp_path / "b.jsonl")
    assert ex.executed == [] and s["findings"] == []
    assert s["transcript"][0]["observation"].startswith("BLOCKED")
    assert json.loads((tmp_path / "b.jsonl").read_text(encoding="utf-8").splitlines()[0])["sql"] == sql[:2000]


@pytest.mark.parametrize("table", ["SecurityAlert; DROP TABLE x", "x` ; DELETE FROM y; `", "mysql.user",
                                   "SecurityAlert -- c", "a b"])
def test_schema_explorer_never_executes_injection(table):
    ex = FakeExecutor()
    investigate({"question": "q"}, "incident_5", FakeLLM([("schema", table), ("answer", "")]), executor=ex)
    assert ex.executed == []


def test_enrich_never_touches_db():
    ex = FakeExecutor()
    investigate({"question": "q"}, "incident_5", FakeLLM([("enrich", "DROP TABLE SecurityAlert"), ("answer", "")]),
                executor=ex)
    assert ex.executed == []
