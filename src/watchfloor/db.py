"""Read-only database access. The only way Watchfloor talks to MySQL."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

import mysql.connector

from watchfloor import config


def ro_connect(incident: str, timeout_ms: int = 10_000):
    """Connect to an incident DB as the read-only user, with a server-side statement timeout."""
    inc = config.INCIDENTS[incident]
    conn = mysql.connector.connect(
        host=config.DB_HOST, port=inc.port, user=config.RO_USER, password=config.RO_PASSWORD,
        database=config.DATABASE_NAME, connection_timeout=10, autocommit=True,
    )
    cur = conn.cursor()
    cur.execute(f"SET SESSION MAX_EXECUTION_TIME={int(timeout_ms)}")
    cur.execute("SET SESSION TRANSACTION READ ONLY")
    cur.close()
    return conn


@contextmanager
def ro_cursor(incident: str, timeout_ms: int = 10_000) -> Iterator:
    conn = ro_connect(incident, timeout_ms)
    try:
        cur = conn.cursor()
        yield cur
        cur.close()
    finally:
        conn.close()
