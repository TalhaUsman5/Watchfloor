"""Evidence store: every executed query becomes a Finding with a stable query_id (Q1, Q2, ...).

The final answer must cite query_ids; answers that cite nothing (or cite unknown/empty findings)
are flagged.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from pydantic import BaseModel, Field

_QID = re.compile(r"\bQ(\d+)\b")


class Finding(BaseModel):
    query_id: str
    sql: str
    row_hash: str
    n_rows: int
    columns: list[str] = Field(default_factory=list)
    summary: str
    preview: list[list[Any]] = Field(default_factory=list)
    truncated: bool = False


def row_hash(columns: list[str], rows: list[tuple]) -> str:
    blob = json.dumps({"c": columns, "r": [list(map(str, r)) for r in rows]}, ensure_ascii=False)
    return "sha256:" + hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


class EvidenceStore(BaseModel):
    findings: list[Finding] = Field(default_factory=list)

    def add(self, sql: str, columns: list[str], rows: list[tuple], *, preview_rows: int = 15,
            max_cell: int = 300, truncated: bool = False) -> Finding:
        qid = f"Q{len(self.findings) + 1}"
        prev = [[(str(v)[:max_cell] if v is not None else None) for v in r] for r in rows[:preview_rows]]
        summary = f"{len(rows)} row(s)" + (" (truncated at row cap)" if truncated else "")
        if columns:
            summary += f"; columns: {', '.join(columns[:12])}"
        f = Finding(query_id=qid, sql=sql, row_hash=row_hash(columns, rows), n_rows=len(rows),
                    columns=columns, summary=summary, preview=prev, truncated=truncated)
        self.findings.append(f)
        return f

    def get(self, qid: str) -> Finding | None:
        return next((f for f in self.findings if f.query_id == qid), None)

    def ids(self) -> list[str]:
        return [f.query_id for f in self.findings]


class CitationReport(BaseModel):
    cited: list[str]
    unknown: list[str]           # cited ids that do not exist
    empty: list[str]             # cited ids whose query returned 0 rows
    flagged: bool                # True => answer is not supported by any valid citation
    reason: str


def check_citations(answer: str, explicit: list[str] | None, store: EvidenceStore) -> CitationReport:
    cited = sorted({*(explicit or []), *(f"Q{m}" for m in _QID.findall(answer or ""))},
                   key=lambda q: int(q[1:]) if q[1:].isdigit() else 0)
    unknown = [q for q in cited if store.get(q) is None]
    empty = [q for q in cited if (f := store.get(q)) is not None and f.n_rows == 0]
    valid = [q for q in cited if q not in unknown and q not in empty]
    if not cited:
        return CitationReport(cited=[], unknown=[], empty=[], flagged=True, reason="uncited answer")
    if not valid:
        return CitationReport(cited=cited, unknown=unknown, empty=empty, flagged=True,
                              reason="no citation points at a non-empty finding")
    reason = "ok" if not unknown else f"unknown citations ignored: {unknown}"
    return CitationReport(cited=cited, unknown=unknown, empty=empty, flagged=False, reason=reason)
