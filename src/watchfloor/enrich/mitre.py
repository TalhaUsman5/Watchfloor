"""Offline MITRE ATT&CK lookup from the enterprise STIX bundle in data/mitre/."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from watchfloor.config import REPO_ROOT
from watchfloor.enrich.bm25 import BM25

DEFAULT_PATH = REPO_ROOT / "data" / "mitre" / "enterprise-attack.json"
_TID = re.compile(r"\bT\d{4}(?:\.\d{3})?\b", re.I)


@dataclass(frozen=True)
class Technique:
    id: str
    name: str
    tactics: tuple[str, ...]
    description: str

    def brief(self, n: int = 300) -> str:
        d = re.sub(r"\(Citation:[^)]*\)", "", self.description).strip()
        return f"{self.id} {self.name} [{', '.join(self.tactics)}]: {d[:n]}"


class MitreIndex:
    def __init__(self, techniques: list[Technique], version: str = "?"):
        self.version = version
        self.by_id = {t.id.upper(): t for t in techniques}
        self.techniques = techniques
        self.bm25 = BM25([f"{t.name} {t.name} {' '.join(t.tactics)} {t.description[:1500]}" for t in techniques])

    @classmethod
    def load(cls, path: Path = DEFAULT_PATH) -> "MitreIndex":
        return _load_cached(str(path))

    def lookup(self, query: str, k: int = 3) -> list[Technique]:
        ids = [m.upper() for m in _TID.findall(query)]
        hits = [self.by_id[i] for i in ids if i in self.by_id]
        if hits:
            return hits[:k]
        return [self.techniques[i] for i, _ in self.bm25.top(query, k)]


@lru_cache(maxsize=2)
def _load_cached(path: str) -> MitreIndex:
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    techs, version = [], "?"
    for o in d["objects"]:
        if o["type"] == "x-mitre-collection":
            version = o.get("x_mitre_version", "?")
        if o["type"] != "attack-pattern" or o.get("revoked") or o.get("x_mitre_deprecated"):
            continue
        ext = next((r["external_id"] for r in o.get("external_references", [])
                    if r.get("source_name") == "mitre-attack"), None)
        if not ext:
            continue
        tactics = tuple(p["phase_name"] for p in o.get("kill_chain_phases", []) if p.get("kill_chain_name") == "mitre-attack")
        techs.append(Technique(ext, o["name"], tactics, o.get("description", "")))
    return MitreIndex(techs, version)
