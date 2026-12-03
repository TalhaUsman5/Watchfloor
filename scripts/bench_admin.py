"""Bench DB administration: start containers, create read-only users, health check.

Usage: uv run python scripts/bench_admin.py {start|create-ro-users|health|all} [--incidents incident_5,incident_39]
Root credentials are used ONLY by `create-ro-users`. `health` connects as the read-only user.
"""
from __future__ import annotations

import argparse
import sys
import time

import docker
import mysql.connector
from docker.errors import NotFound

from watchfloor import config
from watchfloor.db import ro_connect

SELECTED = list(config.INCIDENTS.values())  # narrowed by --incidents (e.g. to run one container at a time)


def start_all(wait_s: int = 180) -> bool:
    client = docker.from_env()
    ok = True
    for inc in SELECTED:
        try:
            c = client.containers.get(inc.container)
        except NotFound:
            print(f"[start] {inc.name}: container missing - run setup_bench first")
            ok = False
            continue
        bindings = (c.attrs.get("HostConfig", {}).get("PortBindings") or {}).get("3306/tcp") or [{}]
        host_port = bindings[0].get("HostPort")
        if host_port != str(inc.port):
            print(f"[start] {inc.name}: bound to host port {host_port}, expected {inc.port} - rerun setup with -Force")
            ok = False
            continue
        if c.status != "running":
            c.start()
            print(f"[start] {inc.name}: started")
    deadline = time.time() + wait_s
    for inc in SELECTED:
        while True:
            try:
                mysql.connector.connect(host=config.DB_HOST, port=inc.port, user=config.ROOT_USER,
                                        password=config.ROOT_PASSWORD, connection_timeout=5).close()
                break
            except mysql.connector.Error:
                if time.time() > deadline:
                    print(f"[start] {inc.name}: not accepting connections on {inc.port}")
                    ok = False
                    break
                time.sleep(2)
    return ok


def create_ro_users() -> bool:
    ok = True
    for inc in SELECTED:
        try:
            conn = mysql.connector.connect(host=config.DB_HOST, port=inc.port, user=config.ROOT_USER,
                                           password=config.ROOT_PASSWORD, connection_timeout=10)
            cur = conn.cursor()
            u, p, db = config.RO_USER, config.RO_PASSWORD, config.DATABASE_NAME
            cur.execute(f"DROP USER IF EXISTS '{u}'@'%'")
            cur.execute(f"CREATE USER '{u}'@'%' IDENTIFIED BY %s WITH MAX_USER_CONNECTIONS 8", (p,))
            cur.execute(f"GRANT SELECT, SHOW VIEW ON `{db}`.* TO '{u}'@'%'")
            cur.execute("FLUSH PRIVILEGES")
            cur.execute(f"SHOW GRANTS FOR '{u}'@'%'")
            grants = [g[0] for g in cur.fetchall()]
            conn.close()
            print(f"[ro-user] {inc.name}: {grants}")
        except mysql.connector.Error as e:
            print(f"[ro-user] {inc.name}: FAILED {e}")
            ok = False
    return ok


def health() -> bool:
    """Every container answers a SELECT as the RO user, and refuses a write."""
    ok = True
    for inc in SELECTED:
        try:
            conn = ro_connect(inc.name)
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=%s",
                        (config.DATABASE_NAME,))
            n_tables = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM SecurityAlert")
            n_alerts = cur.fetchone()[0]
            try:
                cur.execute("CREATE TABLE wf_write_probe (x INT)")
                write_blocked = False
            except mysql.connector.Error:
                write_blocked = True
            conn.close()
            status = "OK" if (n_tables > 0 and write_blocked) else "FAIL"
            ok &= status == "OK"
            print(f"[health] {inc.name}:{inc.port} {status} tables={n_tables} "
                  f"SecurityAlert_rows={n_alerts} write_blocked={write_blocked}")
        except mysql.connector.Error as e:
            ok = False
            print(f"[health] {inc.name}:{inc.port} FAIL {e}")
    return ok


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["start", "create-ro-users", "health", "all"])
    ap.add_argument("--incidents", default=None, help="comma-separated subset (default: all 8)")
    a = ap.parse_args()
    if a.incidents:
        names = [n.strip() for n in a.incidents.split(",") if n.strip()]
        unknown = [n for n in names if n not in config.INCIDENTS]
        if unknown:
            ap.error(f"unknown incidents: {unknown}")
        SELECTED[:] = [config.INCIDENTS[n] for n in names]
    steps = {"start": [start_all], "create-ro-users": [create_ro_users], "health": [health],
             "all": [start_all, create_ro_users, health]}[a.cmd]
    for step in steps:
        if not step():
            print(f"FAILED at {step.__name__}")
            return 1
    print("ALL OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
