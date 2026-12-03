"""Static configuration shared by setup scripts, the agent and the bench runner."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SECRL_ROOT = REPO_ROOT / "third_party" / "SecRL"
SECRL_COMMIT = "a1b234f7a846133f08b7b5e1614c5c63b96f3b5c"
QUESTIONS_DIR = SECRL_ROOT / "secgym" / "questions" / "o1" / "v1"  # SecRL's default (ATTACKS qafile)
DATABASE_NAME = "env_monitor_db"


@dataclass(frozen=True)
class Incident:
    name: str
    port: int

    @property
    def container(self) -> str:
        return self.name

    def qa_file(self, split: str = "test") -> Path:
        return QUESTIONS_DIR / split / f"{self.name}_qa_incident_o1-ga_c42.json"


# Same order and ports as SecRL's secgym/excytin_env.py ATTACKS.
INCIDENTS: dict[str, Incident] = {
    n: Incident(n, p)
    for n, p in [
        ("incident_5", 3306), ("incident_38", 3307), ("incident_34", 3308), ("incident_39", 3309),
        ("incident_55", 3310), ("incident_134", 3311), ("incident_166", 3312), ("incident_322", 3313),
    ]
}

# Setup-only credentials (SecRL defaults). Watchfloor itself never uses these.
ROOT_USER = "root"
ROOT_PASSWORD = "admin"

# The only identity Watchfloor connects with.
RO_USER = os.environ.get("WATCHFLOOR_RO_USER", "watchfloor_ro")
RO_PASSWORD = os.environ.get("WATCHFLOOR_RO_PASSWORD", "watchfloor_ro_local")
DB_HOST = os.environ.get("WATCHFLOOR_DB_HOST", "127.0.0.1")
