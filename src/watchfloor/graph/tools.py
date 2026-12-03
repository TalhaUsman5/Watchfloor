"""Tool layer used by the graph: guarded SQL, schema exploration, enrichment.

All SQL goes through SqlGuard, then a read-only connection. DB output is untrusted data and is
always wrapped in <data> tags before it reaches the LLM.
"""
from __future__ import annotations

import datetime as _dt
import decimal
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from watchfloor.enrich import MitreIndex, RunbookIndex
from watchfloor.enrich.mitre import DEFAULT_PATH as MITRE_PATH
from watchfloor.sql_guard import SqlGuard


@dataclass
class Limits:
    max_steps: int = 25            # matches the paper (max_step = 25); the final answer is the last step
    max_rows: int = 50             # LIMIT injected by the guard; also the fetch cap
    preview_rows: int = 15         # rows shown to the LLM per result
    max_cell_chars: int = 300
    max_observation_chars: int = 6000
    max_input_tokens: int = 600_000  # per question, summed over all LLM calls; beyond => forced answer
    sql_timeout_ms: int = 10_000


class Executor(Protocol):
    def run(self, sql: str) -> tuple[list[str], list[tuple]]: ...
    def close(self) -> None: ...


class MySQLExecutor:
    """Read-only executor; one connection per question."""

    def __init__(self, incident: str, limits: Limits):
        from watchfloor.db import ro_connect
        self.limits = limits
        self.conn = ro_connect(incident, timeout_ms=limits.sql_timeout_ms)

    def run(self, sql: str) -> tuple[list[str], list[tuple]]:
        cur = self.conn.cursor()
        try:
            cur.execute(sql)
            rows = cur.fetchmany(self.limits.max_rows) if cur.with_rows else []
            cols = list(cur.column_names or [])
            if cur.with_rows:
                cur.fetchall()  # drain (LIMIT already bounds this)
            return cols, rows
        finally:
            cur.close()

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:
            pass


def _cell(v: Any, n: int) -> Any:
    if isinstance(v, (bytes, bytearray)):
        v = v.decode("utf-8", "replace")
    if isinstance(v, (_dt.datetime, _dt.date, decimal.Decimal)):
        v = str(v)
    if isinstance(v, str) and len(v) > n:
        return v[:n] + "...[cut]"
    return v


@dataclass
class Tools:
    executor: Executor
    limits: Limits = field(default_factory=Limits)
    guard: SqlGuard | None = None
    blocked_log: Path | None = None
    mitre: MitreIndex | None = None
    runbooks: RunbookIndex | None = None

    def __post_init__(self):
        if self.guard is None:
            self.guard = SqlGuard(max_rows=self.limits.max_rows, blocked_log=self.blocked_log)
        if self.mitre is None and MITRE_PATH.exists():
            self.mitre = MitreIndex.load()
        if self.runbooks is None:
            self.runbooks = RunbookIndex.load()

    # --- SQL -----------------------------------------------------------------------------
    def sql(self, query: str, findings: list[dict], context: dict | None = None) -> tuple[str, dict | None]:
        """Returns (observation, finding_dict|None). Blocked or failed queries create no finding."""
        g = self.guard.check(query, context=context)
        if not g.allowed:
            return f"BLOCKED by sql_guard ({g.category}): {g.reason}. Only single read-only SELECT/SHOW/DESCRIBE.", None
        try:
            cols, rows = self.executor.run(g.sql)
        except Exception as e:  # DB errors are shown to the agent, like SecRL's env does
            return f"SQL error: {type(e).__name__}: {str(e)[:300]}", None
        L = self.limits
        qid = f"Q{len(findings) + 1}"
        preview = [[_cell(v, L.max_cell_chars) for v in r] for r in rows[:L.preview_rows]]
        from watchfloor.evidence.store import row_hash
        finding = {
            "query_id": qid, "sql": g.sql, "row_hash": row_hash(cols, rows), "n_rows": len(rows),
            "columns": cols, "preview": preview, "truncated": len(rows) >= L.max_rows,
            "summary": f"{len(rows)} row(s){' (row cap reached)' if len(rows) >= L.max_rows else ''}",
        }
        body = json.dumps({"columns": cols, "rows": preview}, ensure_ascii=False, default=str)
        if len(body) > L.max_observation_chars:
            body = body[:L.max_observation_chars] + "...[observation truncated]"
        more = f" Showing first {len(preview)}." if len(rows) > len(preview) else ""
        cap = " Row cap reached; refine the query (WHERE / GROUP BY / COUNT)." if finding["truncated"] else ""
        obs = f"[{qid}] executed: {g.sql}\n{len(rows)} row(s).{more}{cap}\n<data>{body}</data>"
        return obs, finding

    # --- schema --------------------------------------------------------------------------
    def schema(self, table: str, findings: list[dict], context: dict | None = None) -> tuple[str, dict | None]:
        table = (table or "").strip().strip("`;")
        q = f"DESCRIBE `{table}`" if table and table.upper() != "TABLES" else "SHOW TABLES"
        if table and not table.replace("_", "").isalnum():
            return "Schema explorer takes a single table name (or empty for SHOW TABLES).", None
        return self.sql(q, findings, context)

    # --- enrichment ----------------------------------------------------------------------
    def enrich(self, query: str) -> str:
        parts = []
        if self.mitre is not None:
            hits = self.mitre.lookup(query, k=3)
            if hits:
                parts.append(f"MITRE ATT&CK v{self.mitre.version}:\n" + "\n".join(t.brief() for t in hits))
        for rb in self.runbooks.search(query, k=2) if self.runbooks else []:
            parts.append("Runbook " + rb.brief())
        return "\n\n".join(parts) or "No enrichment found."
