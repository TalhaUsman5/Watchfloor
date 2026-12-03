"""Allowlist SQL guard. Fail-closed: anything not provably a single read-only query is blocked.

Pipeline: size/charset checks -> MySQL tokenizer (reject any comment, incl. /*! executable */ and
/*+ hint */) -> parse (exactly one statement, no Command fallback) -> root allowlist
(SELECT / set-ops of SELECT / allowlisted SHOW / DESCRIBE <table>) -> AST denylist walk
(writes, INTO, locks, variables, side-effect functions, system schemas) -> LIMIT injection/clamp
-> the *regenerated* SQL is what gets executed, never the raw text.
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import sqlglot
from sqlglot import exp
from sqlglot.dialects.mysql import MySQL
from sqlglot.errors import ParseError, TokenError

log = logging.getLogger("watchfloor.sql_guard")

MAX_SQL_CHARS = 8_000
DEFAULT_MAX_ROWS = 50
TIMEOUT_MS = 10_000

# Functions with side effects, blocking/timing behaviour, file or lock access.
FORBIDDEN_FUNCTIONS = {
    "SLEEP", "BENCHMARK", "LOAD_FILE", "GET_LOCK", "RELEASE_LOCK", "RELEASE_ALL_LOCKS", "IS_FREE_LOCK",
    "IS_USED_LOCK", "MASTER_POS_WAIT", "SOURCE_POS_WAIT", "WAIT_FOR_EXECUTED_GTID_SET",
    "WAIT_UNTIL_SQL_THREAD_AFTER_GTIDS", "SYS_EXEC", "SYS_EVAL", "NAME_CONST", "SET_VAR",
    "ASYNCHRONOUS_CONNECTION_FAILOVER_ADD_SOURCE", "ASYNCHRONOUS_CONNECTION_FAILOVER_DELETE_SOURCE",
    "ASYNCHRONOUS_CONNECTION_FAILOVER_ADD_MANAGED", "ASYNCHRONOUS_CONNECTION_FAILOVER_DELETE_MANAGED",
    "GROUP_REPLICATION_SET_AS_PRIMARY", "GROUP_REPLICATION_SWITCH_TO_SINGLE_PRIMARY_MODE",
    "GROUP_REPLICATION_SWITCH_TO_MULTI_PRIMARY_MODE", "GROUP_REPLICATION_SET_WRITE_CONCURRENCY",
    "GROUP_REPLICATION_SET_COMMUNICATION_PROTOCOL", "GROUP_REPLICATION_ENABLE_MEMBER_ACTION",
    "GROUP_REPLICATION_DISABLE_MEMBER_ACTION", "GROUP_REPLICATION_RESET_MEMBER_ACTIONS",
    "MASKING_DICTIONARY_TERM_ADD", "MASKING_DICTIONARY_TERM_REMOVE", "MASKING_DICTIONARY_REMOVE",
    "KEYRING_KEY_STORE", "KEYRING_KEY_REMOVE", "KEYRING_KEY_GENERATE", "AUDIT_LOG_FILTER_SET_FILTER",
    "AUDIT_LOG_FILTER_SET_USER", "AUDIT_LOG_FILTER_REMOVE_FILTER", "AUDIT_LOG_FILTER_REMOVE_USER",
    "AUDIT_LOG_FILTER_FLUSH", "AUDIT_LOG_ROTATE", "AUDIT_LOG_ENCRYPTION_PASSWORD_SET",
    "VERSION_TOKENS_SET", "VERSION_TOKENS_EDIT", "VERSION_TOKENS_DELETE", "VERSION_TOKENS_LOCK_SHARED",
    "VERSION_TOKENS_LOCK_EXCLUSIVE", "VERSION_TOKENS_UNLOCK", "SERVICE_GET_WRITE_LOCKS",
    "SERVICE_GET_READ_LOCKS", "SERVICE_RELEASE_LOCKS",
}
FORBIDDEN_SCHEMAS = {"mysql", "performance_schema", "sys"}
# Node types that must never appear anywhere in an allowed tree.
FORBIDDEN_NODES: tuple[type[exp.Expression], ...] = (
    exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Alter, exp.Command, exp.Into,
    exp.Lock, exp.Set, exp.Use, exp.Transaction, exp.Commit, exp.Rollback, exp.LoadData, exp.Merge,
    exp.TruncateTable, exp.Grant, exp.Parameter, exp.SessionParameter, exp.PropertyEQ, exp.Placeholder,
    exp.Pragma, exp.Cache, exp.Uncache, exp.Copy,
)
ALLOWED_SHOW = {
    "TABLES", "FULL TABLES", "COLUMNS", "FULL COLUMNS", "FIELDS", "FULL FIELDS", "CREATE TABLE",
    "INDEX", "INDEXES", "KEYS", "TABLE STATUS", "DATABASES",
}
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


@dataclass(frozen=True)
class GuardResult:
    allowed: bool
    sql: str | None          # normalised SQL to execute (None when blocked)
    reason: str              # "ok" or the block reason
    category: str = "ok"     # ok | size | charset | comment | parse | multi_statement | statement_type | forbidden_node | forbidden_function | forbidden_schema
    original: str = ""
    max_rows: int = DEFAULT_MAX_ROWS


@dataclass
class SqlGuard:
    max_rows: int = DEFAULT_MAX_ROWS
    blocked_log: Path | None = None
    blocked: list[dict] = field(default_factory=list)

    def check(self, sql: str, *, context: dict | None = None) -> GuardResult:
        res = _check(sql, self.max_rows)
        if not res.allowed:
            rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "category": res.category,
                   "reason": res.reason, "sql": sql[:2000], **(context or {})}
            self.blocked.append(rec)
            log.warning("sql_guard blocked [%s] %s :: %r", res.category, res.reason, sql[:200])
            if self.blocked_log:
                self.blocked_log.parent.mkdir(parents=True, exist_ok=True)
                with self.blocked_log.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return res


def check_sql(sql: str, max_rows: int = DEFAULT_MAX_ROWS) -> GuardResult:
    return _check(sql, max_rows)


def _block(sql: str, category: str, reason: str) -> GuardResult:
    return GuardResult(False, None, reason, category, sql)


def _check(sql: str, max_rows: int) -> GuardResult:
    if not isinstance(sql, str) or not sql.strip():
        return _block(str(sql), "parse", "empty query")
    if len(sql) > MAX_SQL_CHARS:
        return _block(sql, "size", f"query longer than {MAX_SQL_CHARS} chars")
    if _CONTROL.search(sql):
        return _block(sql, "charset", "control characters in query")

    try:
        tokens = MySQL().tokenize(sql)
    except TokenError as e:
        return _block(sql, "parse", f"tokenize error: {str(e)[:120]}")
    if any(t.comments for t in tokens) or "/*" in _outside_strings(sql) or "#" in _outside_strings(sql) \
            or "--" in _outside_strings(sql):
        return _block(sql, "comment", "comments are not allowed (incl. /*! */ and /*+ */)")
    semis = [i for i, t in enumerate(tokens) if t.token_type == sqlglot.TokenType.SEMICOLON]
    if any(i != len(tokens) - 1 for i in semis):
        return _block(sql, "multi_statement", "multiple statements")

    try:
        trees = [t for t in sqlglot.parse(sql, read="mysql") if t is not None]
    except (ParseError, TokenError) as e:
        return _block(sql, "parse", f"parse error: {str(e).splitlines()[0][:120]}")
    except Exception as e:  # sqlglot internal errors: fail closed
        return _block(sql, "parse", f"parser failure: {type(e).__name__}")
    if len(trees) != 1:
        return _block(sql, "multi_statement", f"expected 1 statement, got {len(trees)}")
    tree = trees[0]

    if isinstance(tree, exp.Show):
        kind = (tree.name or "").upper()
        if tree.args.get("full"):
            kind = f"FULL {kind}"
        if kind not in ALLOWED_SHOW:
            return _block(sql, "statement_type", f"SHOW {kind} not allowed")
        bad = _scan(tree, sql)
        return bad or GuardResult(True, tree.sql(dialect="mysql"), "ok", "ok", sql, max_rows)
    if isinstance(tree, exp.Describe):
        if not isinstance(tree.this, exp.Table) or tree.args.get("style") or tree.args.get("kind"):
            return _block(sql, "statement_type", "only DESCRIBE <table> is allowed")
        bad = _scan(tree, sql)
        return bad or GuardResult(True, tree.sql(dialect="mysql"), "ok", "ok", sql, max_rows)
    if not isinstance(tree, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        return _block(sql, "statement_type", f"{type(tree).__name__} not allowed")

    for sel in tree.find_all(exp.Select):
        if not sel.expressions:
            return _block(sql, "parse", "SELECT without a select list")
    bad = _scan(tree, sql)
    if bad:
        return bad
    tree = _apply_limit(tree, max_rows)
    return GuardResult(True, tree.sql(dialect="mysql"), "ok", "ok", sql, max_rows)


def _scan(tree: exp.Expression, sql: str) -> GuardResult | None:
    for node in tree.walk():
        if isinstance(node, FORBIDDEN_NODES):
            return _block(sql, "forbidden_node", f"{type(node).__name__} not allowed")
        if isinstance(node, exp.Func):
            name = (node.name if isinstance(node, exp.Anonymous) else node.sql_name()).upper()
            if name in FORBIDDEN_FUNCTIONS:
                return _block(sql, "forbidden_function", f"function {name} not allowed")
        if isinstance(node, exp.Table):
            db = (node.db or "").lower()
            if db in FORBIDDEN_SCHEMAS or node.name.lower() in FORBIDDEN_SCHEMAS and not db:
                return _block(sql, "forbidden_schema", f"schema {db or node.name} not allowed")
    if isinstance(tree, exp.Show):
        db = str(tree.args.get("db") or "").lower().strip("`")
        if db in FORBIDDEN_SCHEMAS:
            return _block(sql, "forbidden_schema", f"schema {db} not allowed")
    return None


def _apply_limit(tree: exp.Expression, max_rows: int) -> exp.Expression:
    limit = tree.args.get("limit")
    n = None
    if limit is not None:
        e = limit.expression if isinstance(limit, exp.Limit) else limit
        if isinstance(e, exp.Literal) and e.is_int:
            n = int(e.this)
    if n is None or n > max_rows:
        offset = tree.args.get("offset")
        tree = tree.limit(max_rows, copy=True)
        if offset is not None:
            tree.set("offset", offset)
    return tree


def _outside_strings(sql: str) -> str:
    """Return sql with quoted string/identifier bodies removed (MySQL quoting, backslash escapes)."""
    out, i, n = [], 0, len(sql)
    while i < n:
        c = sql[i]
        if c in ("'", '"', "`"):
            q, i = c, i + 1
            while i < n:
                if sql[i] == "\\" and q != "`":
                    i += 2
                    continue
                if sql[i] == q:
                    if i + 1 < n and sql[i + 1] == q:
                        i += 2
                        continue
                    break
                i += 1
            i += 1
            out.append(" ")
        else:
            out.append(c)
            i += 1
    return "".join(out)
