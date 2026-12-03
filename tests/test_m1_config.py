import subprocess

import pytest

from watchfloor import config


def test_incident_ports_match_secrl():
    """Our port map must equal SecRL's ATTACKS map (checked by parsing its source, no import)."""
    src = (config.SECRL_ROOT / "secgym" / "excytin_env.py").read_text(encoding="utf-8")
    for inc in config.INCIDENTS.values():
        block = src.split(f'"{inc.name}": {{', 1)[1].split("}", 1)[0]
        assert f'"port": "{inc.port}"' in block
        assert f'"qafile": "o1/v1/test/{inc.name}_qa_incident_o1-ga_c42.json"' in block


def test_question_files_exist():
    for inc in config.INCIDENTS.values():
        assert inc.qa_file("test").is_file()
        assert inc.qa_file("train").is_file()


def test_secrl_pinned():
    head = subprocess.check_output(["git", "-C", str(config.SECRL_ROOT), "rev-parse", "HEAD"], text=True).strip()
    assert head == config.SECRL_COMMIT


def test_ro_user_is_not_root():
    assert config.RO_USER not in ("root", "admin")


@pytest.mark.db
def test_health_all_containers():
    import importlib.util, sys
    spec = importlib.util.spec_from_file_location("bench_admin", config.REPO_ROOT / "scripts" / "bench_admin.py")
    mod = importlib.util.module_from_spec(spec); sys.modules["bench_admin"] = mod; spec.loader.exec_module(mod)
    assert mod.health()


@pytest.mark.db
def test_ro_user_cannot_write_or_read_mysql_schema():
    import mysql.connector
    from watchfloor.db import ro_cursor
    with ro_cursor("incident_5") as cur:
        for stmt in ["DELETE FROM SecurityAlert", "DROP TABLE SecurityAlert",
                     "SELECT * FROM mysql.user", "CREATE USER 'x'@'%'"]:
            with pytest.raises(mysql.connector.Error):
                cur.execute(stmt)
                cur.fetchall()
