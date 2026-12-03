"""Local runbook search (BM25 over markdown files in data/runbooks/)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from watchfloor.config import REPO_ROOT
from watchfloor.enrich.bm25 import BM25

DEFAULT_DIR = REPO_ROOT / "data" / "runbooks"


@dataclass(frozen=True)
class Runbook:
    name: str
    text: str

    def brief(self, n: int = 700) -> str:
        return f"[{self.name}] {self.text[:n]}"


class RunbookIndex:
    def __init__(self, runbooks: list[Runbook]):
        self.runbooks = runbooks
        self.bm25 = BM25([r.text for r in runbooks])

    @classmethod
    def load(cls, folder: Path = DEFAULT_DIR) -> "RunbookIndex":
        return cls([Runbook(p.stem, p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.md"))])

    def search(self, query: str, k: int = 2) -> list[Runbook]:
        return [self.runbooks[i] for i, _ in self.bm25.top(query, k)]
