"""Run one investigation end-to-end."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Callable

from watchfloor.graph.build import build_graph, recursion_limit
from watchfloor.graph.tools import Limits, MySQLExecutor, Tools


def full_question(q: dict) -> str:
    """Same text SecRL gives its agents (secgym.utils.utils.get_full_question, no hint)."""
    return f"{q.get('context', '')} {q['question']}".strip()


def investigate(question: dict, incident: str, llm, *, limits: Limits | None = None, executor=None,
                blocked_log: Path | None = None, on_step: Callable[[dict], None] | None = None) -> dict:
    limits = limits or Limits()
    own_exec = executor is None
    executor = executor or MySQLExecutor(incident, limits)
    try:
        tools = Tools(executor=executor, limits=limits, blocked_log=blocked_log)
        graph = build_graph(llm, tools, limits, bench_mode=True, on_step=on_step)
        t0 = time.time()
        state = graph.invoke({"question": full_question(question), "incident": incident},
                             {"recursion_limit": recursion_limit(limits)})
        state["wall_s"] = round(time.time() - t0, 2)
        state["blocked_sql"] = list(tools.guard.blocked)
        return state
    finally:
        if own_exec:
            executor.close()
