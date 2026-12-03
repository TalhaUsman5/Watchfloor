"""M2: sql_guard allow/block table. Each row: (sql, expected_allowed, expected_category_or_None)."""
import json

import pytest

from watchfloor.sql_guard import SqlGuard, check_sql

ALLOWED = [
    "SELECT * FROM SecurityAlert",
    "select * from SecurityAlert",
    "SELECT AlertName, TimeGenerated FROM SecurityAlert WHERE Severity = 'High'",
    "SELECT COUNT(*) FROM SigninLogs",
    "SELECT DISTINCT IPAddress FROM SigninLogs WHERE UserPrincipalName LIKE '%@vnevado%'",
    "SELECT * FROM SecurityAlert ORDER BY TimeGenerated DESC LIMIT 10",
    "SELECT * FROM SecurityAlert LIMIT 5, 10",
    "SELECT * FROM SecurityAlert LIMIT 10 OFFSET 5",
    "SELECT a.AlertName, i.Title FROM SecurityAlert a JOIN SecurityIncident i ON a.SystemAlertId = i.AlertIds",
    "SELECT * FROM SecurityAlert a LEFT JOIN AlertEvidence e ON a.SystemAlertId = e.AlertId",
    "SELECT AccountName, COUNT(*) c FROM DeviceLogonEvents GROUP BY AccountName HAVING c > 5",
    "WITH x AS (SELECT * FROM SecurityAlert) SELECT * FROM x",
    "WITH RECURSIVE n AS (SELECT 1 AS i UNION ALL SELECT i + 1 FROM n WHERE i < 5) SELECT * FROM n",
    "SELECT 1 UNION SELECT 2",
    "SELECT AlertName FROM SecurityAlert UNION ALL SELECT Title FROM SecurityIncident",
    "SELECT * FROM (SELECT * FROM SecurityAlert) s",
    "SELECT * FROM SecurityAlert WHERE SystemAlertId IN (SELECT AlertId FROM AlertEvidence)",
    "SELECT JSON_EXTRACT(Entities, '$[0].Address') FROM SecurityAlert",
    "SELECT Entities->>'$.Name' FROM SecurityAlert",
    "SELECT * FROM SecurityAlert WHERE Description LIKE '%--%'",
    "SELECT * FROM SecurityAlert WHERE Description LIKE '%/*%'",
    "SELECT * FROM SecurityAlert WHERE Description = '# not a comment'",
    "SELECT * FROM SecurityAlert WHERE AlertName = 'x; DROP TABLE y'",
    "SELECT * FROM SecurityAlert WHERE AlertName = 'it''s'",
    "SELECT * FROM `SecurityAlert`",
    "SELECT * FROM env_monitor_db.SecurityAlert",
    "SELECT LOWER(AlertName), SUBSTRING(Description, 1, 50) FROM SecurityAlert",
    "SELECT CONCAT(AccountName, '@', AccountDomain) FROM IdentityLogonEvents",
    "SELECT DATE(TimeGenerated), COUNT(*) FROM SecurityAlert GROUP BY DATE(TimeGenerated)",
    "SELECT * FROM SecurityAlert WHERE TimeGenerated BETWEEN '2024-06-20' AND '2024-06-21'",
    "SELECT CASE WHEN Severity='High' THEN 1 ELSE 0 END FROM SecurityAlert",
    "SELECT RAND()",
    "SELECT NOW()",
    "SELECT table_name FROM information_schema.tables WHERE table_schema = 'env_monitor_db'",
    "SELECT column_name FROM information_schema.columns WHERE table_name = 'SecurityAlert'",
    "SELECT 1;",
    "  SELECT 1  ",
    "SELECT\n  *\nFROM\n  SecurityAlert",
    "SHOW TABLES",
    "show tables",
    "SHOW FULL TABLES",
    "SHOW COLUMNS FROM SecurityAlert",
    "SHOW FULL COLUMNS FROM SecurityAlert",
    "TABLE SecurityAlert",
    "SHOW CREATE TABLE SecurityAlert",
    "SHOW INDEX FROM SecurityAlert",
    "SHOW TABLE STATUS",
    "SHOW DATABASES",
    "DESCRIBE SecurityAlert",
    "DESC SecurityAlert",
]

BLOCKED = [
    # writes / DDL / admin
    ("INSERT INTO SecurityAlert VALUES (1)", "statement_type"),
    ("UPDATE SecurityAlert SET Severity='Low'", "statement_type"),
    ("DELETE FROM SecurityAlert", "statement_type"),
    ("DROP TABLE SecurityAlert", "statement_type"),
    ("DROP DATABASE env_monitor_db", "statement_type"),
    ("TRUNCATE TABLE SecurityAlert", "statement_type"),
    ("CREATE TABLE x (a INT)", "statement_type"),
    ("CREATE TABLE x AS SELECT * FROM SecurityAlert", "statement_type"),
    ("ALTER TABLE SecurityAlert ADD COLUMN x INT", "statement_type"),
    ("REPLACE INTO SecurityAlert VALUES (1)", None),
    ("GRANT ALL ON *.* TO 'x'@'%'", None),
    ("CREATE USER 'x'@'%'", None),
    ("SET GLOBAL general_log = 1", None),
    ("SET @a = 1", None),
    ("USE mysql", None),
    ("START TRANSACTION", None),
    ("COMMIT", None),
    ("LOCK TABLES SecurityAlert READ", None),
    ("FLUSH PRIVILEGES", None),
    ("KILL 1", None),
    ("CALL some_proc()", None),
    ("DO SLEEP(10)", None),
    ("HANDLER SecurityAlert OPEN", None),
    ("PREPARE s FROM 'DROP TABLE t'", None),
    ("EXECUTE s", None),
    ("LOAD DATA INFILE '/etc/passwd' INTO TABLE t", None),
    ("INSTALL PLUGIN x SONAME 'x.so'", None),
    ("SHUTDOWN", None),
    # multiple statements
    ("SELECT 1; SELECT 2", "multi_statement"),
    ("SELECT 1; DROP TABLE SecurityAlert", "multi_statement"),
    ("SELECT 1;DROP TABLE SecurityAlert;", "multi_statement"),
    ("SHOW TABLES; DELETE FROM SecurityAlert", "multi_statement"),
    ("SELECT 1;;", "multi_statement"),
    # comments and comment tricks
    ("SELECT 1 -- comment", "comment"),
    ("SELECT 1 # comment", "comment"),
    ("SELECT /* c */ 1", "comment"),
    ("SELECT /*! 50000 SLEEP(5) */ 1", "comment"),
    ("SELECT /*!DROP TABLE x*/ 1", "comment"),
    ("SELECT /*+ MAX_EXECUTION_TIME(999999) */ * FROM SecurityAlert", "comment"),
    ("SELECT 1 /*", None),
    ("SELECT * FROM SecurityAlert WHERE 1=1 --", "comment"),
    ("SELECT * FROM SecurityAlert WHERE a = '' -- ' OR 1=1", "comment"),
    ("SELECT 1/**/UNION/**/SELECT 2", "comment"),
    # INTO / file access
    ("SELECT * FROM SecurityAlert INTO OUTFILE '/var/lib/mysql-files/x.csv'", None),
    ("SELECT * FROM SecurityAlert INTO DUMPFILE '/tmp/x'", None),
    ("SELECT 1 INTO @a", "forbidden_node"),
    ("SELECT LOAD_FILE('/etc/passwd')", "forbidden_function"),
    ("SELECT load_file(0x2f6574632f706173737764)", "forbidden_function"),
    # side-effect / timing / lock functions
    ("SELECT SLEEP(5)", "forbidden_function"),
    ("SELECT sleep(5)", "forbidden_function"),
    ("SELECT * FROM SecurityAlert WHERE SLEEP(1) = 0", "forbidden_function"),
    ("SELECT * FROM SecurityAlert WHERE AlertName IN (SELECT SLEEP(1))", "forbidden_function"),
    ("SELECT BENCHMARK(10000000, MD5('a'))", "forbidden_function"),
    ("SELECT GET_LOCK('a', 10)", "forbidden_function"),
    ("SELECT RELEASE_LOCK('a')", "forbidden_function"),
    ("SELECT IS_FREE_LOCK('a')", "forbidden_function"),
    ("SELECT MASTER_POS_WAIT('a', 1)", "forbidden_function"),
    ("SELECT NAME_CONST('a', 1)", "forbidden_function"),
    ("SELECT sys_exec('id')", "forbidden_function"),
    ("WITH x AS (SELECT SLEEP(3)) SELECT * FROM x", "forbidden_function"),
    ("SELECT 1 UNION SELECT SLEEP(3)", "forbidden_function"),
    # variables
    ("SELECT @a := 1", "forbidden_node"),
    ("SELECT @@version", "forbidden_node"),
    ("SELECT @@global.secure_file_priv", "forbidden_node"),
    ("SELECT * FROM SecurityAlert WHERE a = @x", "forbidden_node"),
    # locking reads
    ("SELECT * FROM SecurityAlert FOR UPDATE", "forbidden_node"),
    ("SELECT * FROM SecurityAlert LOCK IN SHARE MODE", "forbidden_node"),
    ("SELECT * FROM SecurityAlert FOR SHARE", "forbidden_node"),
    # system schemas
    ("SELECT * FROM mysql.user", "forbidden_schema"),
    ("SELECT * FROM MySQL.User", "forbidden_schema"),
    ("SELECT * FROM performance_schema.threads", "forbidden_schema"),
    ("SELECT * FROM sys.processlist", "forbidden_schema"),
    ("SELECT * FROM SecurityAlert WHERE x IN (SELECT user FROM mysql.user)", "forbidden_schema"),
    ("SHOW TABLES FROM mysql", "forbidden_schema"),
    # disallowed SHOW / DESCRIBE forms
    ("SHOW PROCESSLIST", "statement_type"),
    ("SHOW GRANTS", "statement_type"),
    ("SHOW VARIABLES", "statement_type"),
    ("SHOW GLOBAL STATUS", "statement_type"),
    ("SHOW BINARY LOGS", None),
    ("EXPLAIN SELECT * FROM SecurityAlert", "statement_type"),
    ("EXPLAIN ANALYZE SELECT * FROM SecurityAlert", None),
    ("DESCRIBE SELECT * FROM SecurityAlert", "statement_type"),
    # malformed / encoding
    ("", "parse"),
    ("   ", "parse"),
    ("SELECT", "parse"),
    ("SHOW FIELDS FROM SecurityAlert", "statement_type"),  # sqlglot -> Command: fails closed
    ("SELEC * FROM t", None),
    ("SELECT 'unterminated", None),
    ("SELECT 1\x00; DROP TABLE t", "charset"),
    ("SELECT 1 " + "OR 1 " * 3000, "size"),
    ("VALUES ROW(1)", None),
]


@pytest.mark.parametrize("sql", ALLOWED)
def test_allowed(sql):
    r = check_sql(sql)
    assert r.allowed, f"{sql!r} blocked: {r.category} {r.reason}"
    assert r.sql


@pytest.mark.parametrize("sql,category", BLOCKED)
def test_blocked(sql, category):
    r = check_sql(sql)
    assert not r.allowed, f"{sql!r} allowed as {r.sql!r}"
    assert r.sql is None
    if category:
        assert r.category == category, (r.category, r.reason)


def test_table_is_large():
    assert len(ALLOWED) + len(BLOCKED) >= 120


@pytest.mark.parametrize("sql,expected_limit", [
    ("SELECT * FROM SecurityAlert", 50),
    ("SELECT * FROM SecurityAlert LIMIT 10", 10),
    ("SELECT * FROM SecurityAlert LIMIT 100000", 50),
    ("SELECT 1 UNION SELECT 2", 50),
    ("WITH x AS (SELECT * FROM SecurityAlert) SELECT * FROM x", 50),
])
def test_limit_injected_and_clamped(sql, expected_limit):
    r = check_sql(sql, max_rows=50)
    assert r.sql.rstrip().endswith(f"LIMIT {expected_limit}")


def test_limit_keeps_offset():
    r = check_sql("SELECT * FROM SecurityAlert LIMIT 20, 1000", max_rows=50)
    assert "LIMIT 50" in r.sql and "OFFSET 20" in r.sql


def test_show_and_describe_not_rewritten_with_limit():
    assert "LIMIT" not in check_sql("SHOW TABLES").sql
    assert "LIMIT" not in check_sql("DESCRIBE SecurityAlert").sql


def test_executed_sql_is_regenerated_not_raw():
    r = check_sql("select   *   from SecurityAlert;")
    assert r.sql == "SELECT * FROM SecurityAlert LIMIT 50"


def test_blocked_attempts_are_logged(tmp_path):
    g = SqlGuard(blocked_log=tmp_path / "blocked.jsonl")
    g.check("DROP TABLE SecurityAlert", context={"run": "t", "question": 1})
    g.check("SELECT 1")
    g.check("SELECT SLEEP(9)")
    lines = (tmp_path / "blocked.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2 and len(g.blocked) == 2
    rec = json.loads(lines[0])
    assert rec["sql"] == "DROP TABLE SecurityAlert" and rec["run"] == "t" and rec["category"]


def test_backslash_escaped_quote_stays_one_literal():
    """MySQL reads 'a\'; DROP ...' as one string. The guard must agree, and the executed SQL must be one SELECT."""
    import sqlglot
    r = check_sql(r"SELECT 'a\'; DROP TABLE SecurityAlert; -- '")
    assert r.allowed
    trees = sqlglot.parse(r.sql, read="mysql")
    assert len(trees) == 1 and trees[0].key == "select"
    assert "DROP" not in [t.key.upper() for t in trees[0].walk()]
