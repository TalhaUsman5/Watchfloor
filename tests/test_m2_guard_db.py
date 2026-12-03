"""M2 against live MySQL: allowed queries still run after regeneration; timeout enforced."""
import time

import mysql.connector
import pytest

from test_m2_sql_guard import ALLOWED
from watchfloor.db import ro_cursor
from watchfloor.sql_guard import check_sql

pytestmark = pytest.mark.db

# Queries from the allow-table that reference columns/tables that don't exist in this schema are expected
# to fail with a *DB* error (bad column) - never a syntax error caused by regeneration.
SYNTAX_ERRNO = 1064


@pytest.mark.parametrize("sql", ALLOWED)
def test_regenerated_sql_is_valid_mysql(sql):
    g = check_sql(sql)
    with ro_cursor("incident_5") as cur:
        try:
            cur.execute(g.sql)
            if cur.with_rows:
                cur.fetchall()
        except mysql.connector.Error as e:
            assert e.errno != SYNTAX_ERRNO, f"regenerated SQL is not valid MySQL: {g.sql!r}: {e}"


def test_real_alert_query_returns_rows():
    # (Note: some Entities values in the benchmark data are not valid JSON, so JSON_EXTRACT can error on them.)
    g = check_sql("SELECT AlertName, Entities FROM SecurityAlert WHERE Entities LIKE '%Ip%' LIMIT 3")
    with ro_cursor("incident_5") as cur:
        cur.execute(g.sql)
        assert len(cur.fetchall()) == 3


def test_statement_timeout_kills_slow_query():
    # A plain cross-join COUNT(*) is answered from metadata; this one does ~6.8M LIKE comparisons.
    g = check_sql("SELECT COUNT(*) FROM DeviceProcessEvents a JOIN DeviceProcessEvents b "
                  "ON a.ProcessCommandLine LIKE CONCAT('%', b.FileName, '%')")
    t0 = time.time()
    with ro_cursor("incident_5", timeout_ms=1000) as cur:
        with pytest.raises(mysql.connector.Error) as ei:
            cur.execute(g.sql)
            cur.fetchall()
    assert time.time() - t0 < 10
    assert ei.value.errno == 3024  # ER_QUERY_TIMEOUT: maximum statement execution time exceeded
