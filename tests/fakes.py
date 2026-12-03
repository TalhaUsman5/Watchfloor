"""Test doubles: scripted LLM and in-memory executor."""
from __future__ import annotations

from watchfloor.llm import LLMResult


class FakeLLM:
    """Returns scripted planner actions, then a scripted answer. `planner` items: (action, input)."""

    def __init__(self, planner, answer=None, tokens_per_call=100):
        self.planner = list(planner)
        self.answer = answer or {"answer": "x", "citations": [], "confidence": "low", "rationale": ""}
        self.calls = []
        self.tokens = tokens_per_call

    def complete(self, system, prompt, schema=None):
        self.calls.append((system, prompt, schema))
        if "answer" in (schema or {}).get("properties", {}) and "citations" in schema["properties"]:
            out = self.answer
        else:
            item = self.planner.pop(0) if self.planner else ("answer", "")
            if isinstance(item, dict):
                out = item
            else:
                out = {"hypotheses": ["h1"], "thought": "t", "action": item[0], "input": item[1]}
        return LLMResult(text="", structured=out, model="fake-model",
                         usage={"input_tokens": self.tokens, "output_tokens": 10}, cached=False)


class FakeExecutor:
    def __init__(self, tables=None, rows=None, n_rows=3, fail_on=None):
        self.executed = []
        self.tables = tables or {"SecurityAlert": ["AlertName", "Entities"]}
        self.rows = rows
        self.n_rows = n_rows
        self.fail_on = fail_on

    def run(self, sql):
        self.executed.append(sql)
        if self.fail_on and self.fail_on in sql:
            raise RuntimeError("boom")
        if sql.startswith("SHOW TABLES"):
            return ["Tables_in_env_monitor_db"], [(t,) for t in self.tables]
        if sql.startswith("DESCRIBE"):
            return ["Field", "Type"], [(c, "text") for c in next(iter(self.tables.values()))]
        if self.rows is not None:
            return ["c1", "c2"], list(self.rows)
        return ["c1", "c2"], [(f"v{i}", "198.43.121.209") for i in range(self.n_rows)]

    def close(self):
        pass
