"""Multi-dialect zero-dependency SQL DDL parser & live SQLite PRAGMA introspector."""

from __future__ import annotations

import re
import sqlite3
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib  # type: ignore[import-not-found]


class DdlParseError(ValueError):
    """Raised when a SQL DDL input or SQLite file cannot be parsed or opened."""


DEMO_SCHEMA_DDL = """\
-- Multi-Tenant AI Agent SaaS & Billing Schema (PostgreSQL DDL)

CREATE TABLE organizations (
    id UUID PRIMARY KEY,
    slug VARCHAR(64) NOT NULL UNIQUE,
    name VARCHAR(120) NOT NULL,
    plan_tier VARCHAR(32) NOT NULL DEFAULT 'pro' CHECK (plan_tier IN ('free', 'pro', 'enterprise')),
    credit_balance_cents BIGINT NOT NULL DEFAULT 50000,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE users (
    id UUID PRIMARY KEY,
    org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    email VARCHAR(255) NOT NULL UNIQUE,
    full_name VARCHAR(120) NOT NULL,
    role VARCHAR(32) NOT NULL DEFAULT 'member' CHECK (role IN ('owner', 'admin', 'member', 'viewer')),
    password_hash TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_users_org_id ON users (org_id);

CREATE TABLE agents (
    id UUID PRIMARY KEY,
    org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    name VARCHAR(120) NOT NULL,
    model VARCHAR(64) NOT NULL DEFAULT 'claude-3-7-sonnet',
    temperature NUMERIC(3, 2) NOT NULL DEFAULT 0.20,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_agents_org_id ON agents (org_id);

CREATE TABLE invoices (
    id UUID PRIMARY KEY,
    org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE RESTRICT,
    period_month VARCHAR(7) NOT NULL,
    subtotal_cents BIGINT NOT NULL DEFAULT 0,
    status VARCHAR(24) NOT NULL DEFAULT 'open' CHECK (status IN ('draft', 'open', 'paid', 'void')),
    issued_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_invoices_org_id ON invoices (org_id, period_month);

CREATE TABLE api_keys (
    id UUID PRIMARY KEY,
    org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    key_prefix VARCHAR(24) NOT NULL,
    key_hash TEXT NOT NULL UNIQUE,
    scopes VARCHAR(128) NOT NULL DEFAULT 'agents:run,runs:read',
    expires_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_api_keys_org_id ON api_keys (org_id);
CREATE INDEX idx_api_keys_user_id ON api_keys (user_id);

CREATE TABLE runs (
    id UUID PRIMARY KEY,
    agent_id UUID NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
    user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    prompt_tokens INT NOT NULL DEFAULT 0,
    completion_tokens INT NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0.0,
    status VARCHAR(24) NOT NULL DEFAULT 'succeeded' CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_runs_agent_id ON runs (agent_id, created_at);

CREATE TABLE audit_logs (
    id BIGINT PRIMARY KEY,
    org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    actor_id UUID REFERENCES users(id) ON DELETE SET NULL,
    invoice_id UUID REFERENCES invoices(id) ON DELETE SET NULL,
    event_action VARCHAR(80) NOT NULL,
    ip_address VARCHAR(45) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_audit_logs_org_id ON audit_logs (org_id, created_at);
CREATE INDEX idx_audit_logs_actor_id ON audit_logs (actor_id);
CREATE INDEX idx_audit_logs_invoice_id ON audit_logs (invoice_id);
"""


@dataclass
class DdlCanvasConfig:
    """Optional workspace configuration loaded from .ddlcanvas.toml or pyproject.toml."""

    theme: str = "midnight"
    dialect: str = "auto"
    fail_on: str = "none"
    ignore_rules: tuple[str, ...] = ()


@dataclass
class ColumnDef:
    """Normalized representation of a database column."""

    name: str
    raw_type: str
    base_type: str
    nullable: bool = True
    primary_key: bool = False
    unique: bool = False
    default: str | None = None
    check_expr: str | None = None
    auto_increment: bool = False


@dataclass
class ForeignKeyDef:
    """Normalized representation of a foreign-key constraint."""

    name: str | None
    source_table: str
    columns: tuple[str, ...]
    ref_table: str
    ref_columns: tuple[str, ...]
    on_delete: str = "NO ACTION"
    on_update: str = "NO ACTION"
    ref_schema: str | None = None


@dataclass
class IndexDef:
    """Normalized representation of an explicit or constraint-backed index."""

    name: str
    table_name: str
    columns: tuple[str, ...]
    unique: bool = False
    implicit: bool = False


@dataclass
class CheckConstraintDef:
    """Normalized representation of a table or column CHECK constraint."""

    name: str | None
    expression: str


@dataclass
class TableDef:
    """Normalized representation of a database table and its constraints."""

    name: str
    schema: str | None = None
    columns: list[ColumnDef] = field(default_factory=list)
    primary_key: tuple[str, ...] = ()
    foreign_keys: list[ForeignKeyDef] = field(default_factory=list)
    indexes: list[IndexDef] = field(default_factory=list)
    checks: list[CheckConstraintDef] = field(default_factory=list)

    @property
    def display_name(self) -> str:
        if self.schema and self.schema.lower() not in ("public", "main", "dbo"):
            return f"{self.schema}.{self.name}"
        return self.name

    @property
    def fk_column_names(self) -> set[str]:
        return {col.lower() for fk in self.foreign_keys for col in fk.columns}

    def get_column(self, col_name: str) -> ColumnDef | None:
        target = col_name.lower()
        for col in self.columns:
            if col.name.lower() == target:
                return col
        return None


@dataclass
class SchemaGraph:
    """Complete parsed relational schema graph."""

    tables: list[TableDef]
    dialect: str = "postgres"
    source_name: str = "schema.sql"

    def find_table(self, name: str, schema: str | None = None) -> TableDef | None:
        target_name = name.lower()
        if schema:
            target_schema = schema.lower()
            for tbl in self.tables:
                tbl_schema = (tbl.schema or "").lower()
                if tbl.name.lower() == target_name and tbl_schema == target_schema:
                    return tbl
        for tbl in self.tables:
            if tbl.name.lower() == target_name or tbl.display_name.lower() == target_name:
                return tbl
        return None


_CONSTRAINT_KEYWORDS = frozenset(
    {
        "PRIMARY",
        "NOT",
        "NULL",
        "UNIQUE",
        "CHECK",
        "DEFAULT",
        "REFERENCES",
        "CONSTRAINT",
        "COLLATE",
        "GENERATED",
        "AUTOINCREMENT",
        "AUTO_INCREMENT",
        "COMMENT",
        "ON",
    }
)

_SQLITE_MAGIC = b"SQLite format 3\x00"


def load_project_config(start_dir: Path | None = None) -> DdlCanvasConfig:
    """Load optional [tool.ddlcanvas] or .ddlcanvas.toml configuration."""
    root = (start_dir or Path.cwd()).resolve()
    dot_cfg = root / ".ddlcanvas.toml"
    raw_section: dict[str, Any] = {}

    if dot_cfg.is_file():
        with dot_cfg.open("rb") as fh:
            loaded = tomllib.load(fh)
        if isinstance(loaded, dict):
            raw_section = loaded
    else:
        pyproj = root / "pyproject.toml"
        if pyproj.is_file():
            with pyproj.open("rb") as fh:
                loaded = tomllib.load(fh)
            tool_tbl = loaded.get("tool", {}) if isinstance(loaded, dict) else {}
            if isinstance(tool_tbl, dict) and isinstance(tool_tbl.get("ddlcanvas"), dict):
                raw_section = tool_tbl["ddlcanvas"]

    theme = str(raw_section.get("theme", "midnight")).strip().lower()
    dialect = str(raw_section.get("dialect", "auto")).strip().lower()
    fail_on = str(raw_section.get("fail_on", "none")).strip().lower()
    ignore_raw = raw_section.get("ignore_rules", ())
    ignore_rules: tuple[str, ...] = ()
    if isinstance(ignore_raw, list):
        ignore_rules = tuple(str(item).strip().upper() for item in ignore_raw if str(item).strip())

    return DdlCanvasConfig(
        theme=theme if theme in ("midnight", "emerald", "blueprint") else "midnight",
        dialect=dialect if dialect in ("auto", "postgres", "mysql", "sqlite") else "auto",
        fail_on=fail_on if fail_on in ("critical", "high", "medium", "low", "none") else "none",
        ignore_rules=ignore_rules,
    )


def load_demo_schema() -> SchemaGraph:
    """Parse and return the built-in 7-table Multi-Tenant AI SaaS demo schema."""
    return parse_ddl(DEMO_SCHEMA_DDL, dialect="postgres", source_name="demo_saas.sql")


def load_schema(
    path: str | Path | None = None,
    *,
    ddl_text: str | None = None,
    demo: bool = False,
    dialect: str = "auto",
) -> SchemaGraph:
    """Load a SchemaGraph from a .sql file, live .db/.sqlite file, raw DDL string, or --demo."""
    if demo:
        return load_demo_schema()
    if ddl_text is not None:
        return parse_ddl(ddl_text, dialect=dialect, source_name="inline.sql")
    if path is None:
        raise DdlParseError("Provide a .sql / .db file path, ddl_text, or demo=True.")

    file_path = Path(path)
    if not file_path.exists():
        raise DdlParseError(f"Input path does not exist: {file_path.name}")
    if file_path.is_dir():
        raise DdlParseError(f"Expected a .sql or .db file, got directory: {file_path.name}")

    with file_path.open("rb") as fh:
        header = fh.read(16)

    suffix = file_path.suffix.lower()
    if header == _SQLITE_MAGIC or suffix in (".db", ".sqlite", ".sqlite3"):
        return introspect_sqlite_db(file_path)

    try:
        raw_sql = file_path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise DdlParseError(f"File is neither a valid SQLite database nor UTF-8 SQL: {file_path.name}") from exc

    return parse_ddl(raw_sql, dialect=dialect, source_name=file_path.name)


def detect_dialect(sql: str) -> str:
    """Auto-detect SQL dialect (postgres, mysql, or sqlite) from DDL tokens."""
    upper = sql.upper()
    if (
        "`" in sql
        or "AUTO_INCREMENT" in upper
        or re.search(r"\bENGINE\s*=", upper)
        or re.search(r"\bUNSIGNED\b", upper)
    ):
        return "mysql"
    if (
        "AUTOINCREMENT" in upper
        or "WITHOUT ROWID" in upper
        or re.search(r"\)\s*STRICT\s*;", upper)
    ):
        return "sqlite"
    return "postgres"


def strip_sql_comments(sql: str) -> str:
    """Remove --, #, and /* */ comments while preserving string literals and quoted identifiers."""
    out: list[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        # Line comment: --
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            i += 2
            while i < n and sql[i] != "\n":
                i += 1
            continue
        # MySQL line comment: #
        if ch == "#":
            i += 1
            while i < n and sql[i] != "\n":
                i += 1
            continue
        # Block comment: /* ... */
        if ch == "/" and i + 1 < n and sql[i + 1] == "*":
            i += 2
            while i + 1 < n and not (sql[i] == "*" and sql[i + 1] == "/"):
                if sql[i] == "\n":
                    out.append("\n")
                i += 1
            i += 2
            out.append(" ")
            continue
        # Quoted string or quoted identifier
        if ch in ("'", '"', "`"):
            quote_ch = ch
            out.append(ch)
            i += 1
            while i < n:
                c = sql[i]
                out.append(c)
                if c == "\\" and quote_ch == "'" and i + 1 < n:
                    i += 1
                    out.append(sql[i])
                    i += 1
                    continue
                if c == quote_ch:
                    if i + 1 < n and sql[i + 1] == quote_ch:
                        out.append(sql[i + 1])
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        # Bracket identifier [...]
        if ch == "[":
            out.append(ch)
            i += 1
            while i < n:
                c = sql[i]
                out.append(c)
                i += 1
                if c == "]":
                    break
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def split_sql_statements(sql: str) -> list[str]:
    """Split comment-stripped SQL into statements on top-level semicolons (handling quotes and $$ blocks)."""
    statements: list[str] = []
    buf: list[str] = []
    i = 0
    n = len(sql)
    paren_depth = 0

    while i < n:
        ch = sql[i]
        if ch in ("'", '"', "`"):
            quote_ch = ch
            buf.append(ch)
            i += 1
            while i < n:
                c = sql[i]
                buf.append(c)
                if c == "\\" and quote_ch == "'" and i + 1 < n:
                    i += 1
                    buf.append(sql[i])
                    i += 1
                    continue
                if c == quote_ch:
                    if i + 1 < n and sql[i + 1] == quote_ch:
                        buf.append(sql[i + 1])
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if ch == "[":
            buf.append(ch)
            i += 1
            while i < n:
                c = sql[i]
                buf.append(c)
                i += 1
                if c == "]":
                    break
            continue
        # Postgres dollar-quoted block: $tag$...$tag$
        if ch == "$":
            tag_match = re.match(r"\$[A-Za-z0-9_]*\$", sql[i:])
            if tag_match:
                tag = tag_match.group(0)
                buf.append(tag)
                i += len(tag)
                end_idx = sql.find(tag, i)
                if end_idx == -1:
                    buf.append(sql[i:])
                    break
                buf.append(sql[i : end_idx + len(tag)])
                i = end_idx + len(tag)
                continue
        if ch == "(":
            paren_depth += 1
            buf.append(ch)
            i += 1
            continue
        if ch == ")":
            paren_depth = max(0, paren_depth - 1)
            buf.append(ch)
            i += 1
            continue
        if ch == ";" and paren_depth == 0:
            stmt = "".join(buf).strip()
            if stmt:
                statements.append(stmt)
            buf.clear()
            i += 1
            continue
        buf.append(ch)
        i += 1

    trailing = "".join(buf).strip()
    if trailing:
        statements.append(trailing)
    return statements


def _split_top_level_commas(body: str) -> list[str]:
    """Split a parenthesized list or CREATE TABLE body on commas at paren_depth == 0."""
    items: list[str] = []
    buf: list[str] = []
    depth = 0
    i = 0
    n = len(body)

    while i < n:
        ch = body[i]
        if ch in ("'", '"', "`"):
            quote_ch = ch
            buf.append(ch)
            i += 1
            while i < n:
                c = body[i]
                buf.append(c)
                if c == "\\" and quote_ch == "'" and i + 1 < n:
                    i += 1
                    buf.append(body[i])
                    i += 1
                    continue
                if c == quote_ch:
                    if i + 1 < n and body[i + 1] == quote_ch:
                        buf.append(body[i + 1])
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if ch == "[":
            buf.append(ch)
            i += 1
            while i < n:
                c = body[i]
                buf.append(c)
                i += 1
                if c == "]":
                    break
            continue
        if ch == "(":
            depth += 1
            buf.append(ch)
        elif ch == ")":
            depth = max(0, depth - 1)
            buf.append(ch)
        elif ch == "," and depth == 0:
            piece = "".join(buf).strip()
            if piece:
                items.append(piece)
            buf.clear()
        else:
            buf.append(ch)
        i += 1

    tail = "".join(buf).strip()
    if tail:
        items.append(tail)
    return items


def _unquote_ident(token: str) -> str:
    """Strip SQL identifier quotes (", `, []) and unescape doubled quotes."""
    t = token.strip()
    if len(t) >= 2:
        if t[0] == '"' and t[-1] == '"':
            return t[1:-1].replace('""', '"')
        if t[0] == "`" and t[-1] == "`":
            return t[1:-1].replace("``", "`")
        if t[0] == "[" and t[-1] == "]":
            return t[1:-1]
    return t


_IDENT_PART_RE = r'(?:"(?:[^"]|"")+"|`(?:[^`]|``)+`|\[[^\]]+\]|[A-Za-z_][A-Za-z0-9_$]*)'
_QUALIFIED_IDENT_RE = re.compile(rf"^\s*({_IDENT_PART_RE})(?:\s*\.\s*({_IDENT_PART_RE}))?")


def _parse_qualified_ident(text: str) -> tuple[str | None, str, str]:
    """Parse optional [schema.]name at start of text -> (schema, name, remainder)."""
    match = _QUALIFIED_IDENT_RE.match(text)
    if not match:
        raise DdlParseError(f"Expected SQL identifier near: {text[:40]!r}")
    first, second = match.group(1), match.group(2)
    rest = text[match.end() :]
    if second is not None:
        return _unquote_ident(first), _unquote_ident(second), rest
    return None, _unquote_ident(first), rest


def _extract_balanced_parens(text: str) -> tuple[str, str]:
    """Given text starting at or before '(', extract (inside_parens, remainder_after_close_paren)."""
    stripped = text.lstrip()
    if not stripped.startswith("("):
        raise DdlParseError(f"Expected '(' near: {stripped[:40]!r}")
    depth = 0
    i = 0
    n = len(stripped)
    while i < n:
        ch = stripped[i]
        if ch in ("'", '"', "`"):
            quote_ch = ch
            i += 1
            while i < n:
                c = stripped[i]
                if c == "\\" and quote_ch == "'" and i + 1 < n:
                    i += 2
                    continue
                if c == quote_ch:
                    if i + 1 < n and stripped[i + 1] == quote_ch:
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if ch == "[":
            i += 1
            while i < n and stripped[i] != "]":
                i += 1
            i += 1
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return stripped[1:i], stripped[i + 1 :]
        i += 1
    raise DdlParseError("Unbalanced parentheses in SQL DDL statement.")


def _parse_ident_list(paren_inner: str) -> tuple[str, ...]:
    """Parse '(col1, col2(255) ASC, ...)' inner string into clean column names."""
    cols: list[str] = []
    for raw_item in _split_top_level_commas(paren_inner):
        item = raw_item.strip()
        if not item:
            continue
        # Handle functional index expressions like LOWER(email)
        func_match = re.match(rf"^[A-Za-z_][A-Za-z0-9_]*\s*\(\s*({_IDENT_PART_RE})\s*\)", item)
        if func_match:
            cols.append(_unquote_ident(func_match.group(1)))
            continue
        id_match = re.match(rf"^({_IDENT_PART_RE})", item)
        if id_match:
            cols.append(_unquote_ident(id_match.group(1)))
    return tuple(cols)


def _extract_referential_actions(tail: str) -> tuple[str, str]:
    """Extract ON DELETE and ON UPDATE actions from a REFERENCES clause tail."""
    on_delete = "NO ACTION"
    on_update = "NO ACTION"
    del_match = re.search(
        r"\bON\s+DELETE\s+(CASCADE|SET\s+NULL|SET\s+DEFAULT|RESTRICT|NO\s+ACTION)\b",
        tail,
        flags=re.IGNORECASE,
    )
    if del_match:
        on_delete = re.sub(r"\s+", " ", del_match.group(1).upper())
    upd_match = re.search(
        r"\bON\s+UPDATE\s+(CASCADE|SET\s+NULL|SET\s+DEFAULT|RESTRICT|NO\s+ACTION)\b",
        tail,
        flags=re.IGNORECASE,
    )
    if upd_match:
        on_update = re.sub(r"\s+", " ", upd_match.group(1).upper())
    return on_delete, on_update


def _parse_references_clause(
    text: str,
    *,
    constraint_name: str | None,
    source_table: str,
    source_cols: tuple[str, ...],
) -> ForeignKeyDef | None:
    """Parse 'REFERENCES [schema.]target [(col1, ...)] [ON DELETE ...] [ON UPDATE ...]'."""
    ref_match = re.search(r"\bREFERENCES\b", text, flags=re.IGNORECASE)
    if not ref_match:
        return None
    after_ref = text[ref_match.end() :]
    ref_schema, ref_table, rest = _parse_qualified_ident(after_ref)
    rest_stripped = rest.lstrip()
    ref_cols: tuple[str, ...] = ()
    if rest_stripped.startswith("("):
        inner, rest_stripped = _extract_balanced_parens(rest_stripped)
        ref_cols = _parse_ident_list(inner)
    on_delete, on_update = _extract_referential_actions(rest_stripped)
    return ForeignKeyDef(
        name=constraint_name,
        source_table=source_table,
        columns=source_cols,
        ref_table=ref_table,
        ref_columns=ref_cols,
        on_delete=on_delete,
        on_update=on_update,
        ref_schema=ref_schema,
    )


def _consume_column_type(rest: str) -> tuple[str, str, str]:
    """Extract (raw_type, base_type, remaining_constraints) from text following a column name."""
    s = rest.lstrip()
    if not s:
        return "ANY", "ANY", ""

    first_word_match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)", s)
    if not first_word_match:
        return "ANY", "ANY", s

    first_upper = first_word_match.group(1).upper()
    if first_upper in _CONSTRAINT_KEYWORDS:
        return "ANY", "ANY", s

    pos = first_word_match.end()
    tokens: list[str] = [first_upper]
    raw_parts: list[str] = [first_upper]

    # Optional precision/length immediately after first word, e.g. VARCHAR(255) or TIMESTAMP(6)
    after_first = s[pos:].lstrip()
    if after_first.startswith("("):
        inner, after_parens = _extract_balanced_parens(after_first)
        raw_parts.append(f"({inner.strip()})")
        s_rem = after_parens
    else:
        s_rem = s[pos:]

    # Multi-word SQL type suffixes
    multi_patterns: list[tuple[str, str]] = [
        (r"^\s+PRECISION\b", "PRECISION"),
        (r"^\s+VARYING\b", "VARYING"),
        (r"^\s+WITH\s+TIME\s+ZONE\b", "WITH TIME ZONE"),
        (r"^\s+WITHOUT\s+TIME\s+ZONE\b", "WITHOUT TIME ZONE"),
        (r"^\s+UNSIGNED\b", "UNSIGNED"),
    ]
    progressed = True
    while progressed:
        progressed = False
        for pattern, canonical in multi_patterns:
            m = re.match(pattern, s_rem, flags=re.IGNORECASE)
            if m:
                tokens.append(canonical)
                raw_parts.append(f" {canonical}")
                s_rem = s_rem[m.end() :]
                maybe_paren = s_rem.lstrip()
                if maybe_paren.startswith("(") and canonical == "VARYING":
                    inner, s_rem = _extract_balanced_parens(maybe_paren)
                    raw_parts.append(f"({inner.strip()})")
                progressed = True
                break

    # Postgres array suffix []
    arr_match = re.match(r"^\s*(\[\s*\])+", s_rem)
    if arr_match:
        raw_parts.append("[]")
        s_rem = s_rem[arr_match.end() :]

    raw_type = "".join(raw_parts).strip()
    base_words = [t for t in tokens if t != "UNSIGNED"]
    base_type = " ".join(base_words)
    return raw_type, base_type, s_rem


def _extract_default_expr(constraints_sql: str) -> str | None:
    """Extract DEFAULT <literal | function_call | (expr)> cleanly."""
    m = re.search(r"\bDEFAULT\b", constraints_sql, flags=re.IGNORECASE)
    if not m:
        return None
    s = constraints_sql[m.end() :].lstrip()
    if not s:
        return None
    if s.startswith("("):
        inner, _ = _extract_balanced_parens(s)
        return f"({inner.strip()})"
    if s[0] in ("'", '"'):
        quote_ch = s[0]
        i = 1
        while i < len(s):
            if s[i] == "\\" and i + 1 < len(s):
                i += 2
                continue
            if s[i] == quote_ch:
                if i + 1 < len(s) and s[i + 1] == quote_ch:
                    i += 2
                    continue
                return s[: i + 1]
            i += 1
        return s
    tok_match = re.match(r"^([A-Za-z0-9_.+-]+)", s)
    if not tok_match:
        return None
    token = tok_match.group(1)
    after = s[tok_match.end() :].lstrip()
    if after.startswith("("):
        inner, _ = _extract_balanced_parens(after)
        return f"{token}({inner.strip()})"
    return token


def _extract_check_expr(constraints_sql: str) -> str | None:
    """Extract CHECK (<expr>) inner expression if present."""
    m = re.search(r"\bCHECK\s*\(", constraints_sql, flags=re.IGNORECASE)
    if not m:
        return None
    paren_start = constraints_sql.find("(", m.start())
    inner, _ = _extract_balanced_parens(constraints_sql[paren_start:])
    return inner.strip()


def _parse_table_item(item: str, table: TableDef) -> None:
    """Parse a single comma-separated entry inside CREATE TABLE (...)."""
    s = item.strip()
    if not s:
        return

    constraint_name: str | None = None
    # Check optional leading CONSTRAINT <name> only when not a quoted column named "constraint"
    if not s.startswith(('"', "`", "[")):
        c_match = re.match(
            rf"^CONSTRAINT\s+({_IDENT_PART_RE})\s+(?=(?:PRIMARY|FOREIGN|UNIQUE|CHECK)\b)",
            s,
            flags=re.IGNORECASE,
        )
        if c_match:
            constraint_name = _unquote_ident(c_match.group(1))
            s = s[c_match.end() :].lstrip()

    if not s.startswith(('"', "`", "[")):
        # Table-level PRIMARY KEY (...)
        pk_match = re.match(r"^PRIMARY\s+KEY\b", s, flags=re.IGNORECASE)
        if pk_match:
            after = s[pk_match.end() :].lstrip()
            # Optional USING BTREE before '('
            after = re.sub(r"^USING\s+[A-Za-z_]+\s*", "", after, flags=re.IGNORECASE)
            if after.startswith("("):
                inner, _ = _extract_balanced_parens(after)
                pk_cols = _parse_ident_list(inner)
                table.primary_key = pk_cols
                return

        # Table-level FOREIGN KEY (...) REFERENCES ...
        fk_match = re.match(r"^FOREIGN\s+KEY\b", s, flags=re.IGNORECASE)
        if fk_match:
            after = s[fk_match.end() :].lstrip()
            # Optional index_name in MySQL FOREIGN KEY [idx_name] (cols)
            if not after.startswith("("):
                _, _, after = _parse_qualified_ident(after)
                after = after.lstrip()
            inner, rest = _extract_balanced_parens(after)
            src_cols = _parse_ident_list(inner)
            fk_def = _parse_references_clause(
                rest,
                constraint_name=constraint_name,
                source_table=table.name,
                source_cols=src_cols,
            )
            if fk_def is not None:
                table.foreign_keys.append(fk_def)
            return

        # Table-level UNIQUE [INDEX|KEY] [name] (...)
        uq_match = re.match(r"^UNIQUE(?:\s+(?:INDEX|KEY))?\b", s, flags=re.IGNORECASE)
        if uq_match:
            after = s[uq_match.end() :].lstrip()
            idx_name = constraint_name
            if not after.startswith("("):
                _, parsed_idx_name, after = _parse_qualified_ident(after)
                idx_name = idx_name or parsed_idx_name
                after = after.lstrip()
            after = re.sub(r"^USING\s+[A-Za-z_]+\s*", "", after, flags=re.IGNORECASE)
            if after.startswith("("):
                inner, _ = _extract_balanced_parens(after)
                uq_cols = _parse_ident_list(inner)
                if uq_cols:
                    final_name = idx_name or f"uq_{table.name}_{'_'.join(uq_cols)}"
                    table.indexes.append(
                        IndexDef(
                            name=final_name,
                            table_name=table.name,
                            columns=uq_cols,
                            unique=True,
                            implicit=True,
                        )
                    )
                    if len(uq_cols) == 1:
                        col_obj = table.get_column(uq_cols[0])
                        if col_obj is not None:
                            col_obj.unique = True
                return

        # Table-level CHECK (...)
        chk_match = re.match(r"^CHECK\s*\(", s, flags=re.IGNORECASE)
        if chk_match:
            paren_pos = s.find("(")
            inner, _ = _extract_balanced_parens(s[paren_pos:])
            table.checks.append(CheckConstraintDef(name=constraint_name, expression=inner.strip()))
            return

        # MySQL inline INDEX / KEY / FULLTEXT / SPATIAL definitions
        mysql_idx_match = re.match(
            r"^(?:(?:FULLTEXT|SPATIAL)\s+)?(?:INDEX|KEY)\b",
            s,
            flags=re.IGNORECASE,
        )
        if mysql_idx_match:
            after = s[mysql_idx_match.end() :].lstrip()
            after_clean = re.sub(r"^USING\s+[A-Za-z_]+\s*", "", after, flags=re.IGNORECASE)
            idx_name_opt: str | None = None
            has_col_parens = after_clean.startswith("(")
            if not has_col_parens:
                id_m = re.match(rf"^({_IDENT_PART_RE})\s*(.*)$", after_clean, flags=re.DOTALL)
                if id_m:
                    cand_name = _unquote_ident(id_m.group(1))
                    rem = re.sub(r"^USING\s+[A-Za-z_]+\s*", "", id_m.group(2).lstrip(), flags=re.IGNORECASE)
                    if rem.startswith("("):
                        idx_name_opt = cand_name
                        after_clean = rem
                        has_col_parens = True
            if has_col_parens:
                inner, _ = _extract_balanced_parens(after_clean)
                idx_cols = _parse_ident_list(inner)
                if idx_cols:
                    table.indexes.append(
                        IndexDef(
                            name=idx_name_opt or f"idx_{table.name}_{'_'.join(idx_cols)}",
                            table_name=table.name,
                            columns=idx_cols,
                            unique=False,
                            implicit=False,
                        )
                    )
                return

    # Otherwise: Column definition
    col_match = re.match(rf"^({_IDENT_PART_RE})(.*)$", s, flags=re.DOTALL)
    if not col_match:
        return
    col_name = _unquote_ident(col_match.group(1))
    after_name = col_match.group(2)
    raw_type, base_type, constraints_sql = _consume_column_type(after_name)
    upper_c = constraints_sql.upper()

    is_pk = bool(re.search(r"\bPRIMARY\s+KEY\b", upper_c))
    is_auto = bool(
        re.search(r"\b(?:AUTOINCREMENT|AUTO_INCREMENT|GENERATED\s+ALWAYS\s+AS\s+IDENTITY)\b", upper_c)
        or base_type in ("SERIAL", "BIGSERIAL", "SMALLSERIAL")
    )
    is_not_null = is_pk or is_auto or bool(re.search(r"\bNOT\s+NULL\b", upper_c))
    is_unique = bool(re.search(r"\bUNIQUE\b", upper_c))
    default_expr = _extract_default_expr(constraints_sql)
    check_expr = _extract_check_expr(constraints_sql)

    col_def = ColumnDef(
        name=col_name,
        raw_type=raw_type,
        base_type=base_type,
        nullable=not is_not_null,
        primary_key=is_pk,
        unique=is_unique,
        default=default_expr,
        check_expr=check_expr,
        auto_increment=is_auto,
    )
    table.columns.append(col_def)

    if is_pk and col_name not in table.primary_key:
        table.primary_key = (*table.primary_key, col_name)

    if is_unique:
        table.indexes.append(
            IndexDef(
                name=f"uq_{table.name}_{col_name}",
                table_name=table.name,
                columns=(col_name,),
                unique=True,
                implicit=True,
            )
        )

    if check_expr is not None:
        table.checks.append(CheckConstraintDef(name=None, expression=check_expr))

    if re.search(r"\bREFERENCES\b", upper_c):
        inline_cname: str | None = None
        cm = re.search(rf"\bCONSTRAINT\s+({_IDENT_PART_RE})\s+REFERENCES\b", constraints_sql, flags=re.IGNORECASE)
        if cm:
            inline_cname = _unquote_ident(cm.group(1))
        fk_def = _parse_references_clause(
            constraints_sql,
            constraint_name=inline_cname,
            source_table=table.name,
            source_cols=(col_name,),
        )
        if fk_def is not None:
            table.foreign_keys.append(fk_def)


def _finalize_table_pk_state(table: TableDef) -> None:
    """Synchronize table.primary_key tuple with column primary_key/nullable flags & implicit PK index."""
    if table.primary_key:
        for pk_col in table.primary_key:
            col = table.get_column(pk_col)
            if col is not None:
                col.primary_key = True
                col.nullable = False
        has_pk_idx = any(
            idx.implicit and tuple(c.lower() for c in idx.columns) == tuple(c.lower() for c in table.primary_key)
            for idx in table.indexes
        )
        if not has_pk_idx:
            table.indexes.insert(
                0,
                IndexDef(
                    name=f"pk_{table.name}",
                    table_name=table.name,
                    columns=table.primary_key,
                    unique=True,
                    implicit=True,
                ),
            )


def _parse_create_table(stmt: str) -> TableDef | None:
    m = re.match(
        r"^CREATE\s+(?:(?:TEMP|TEMPORARY|UNLOGGED)\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?",
        stmt,
        flags=re.IGNORECASE,
    )
    if not m:
        return None
    rest = stmt[m.end() :]
    schema_name, table_name, after_name = _parse_qualified_ident(rest)
    after_stripped = after_name.lstrip()
    if not after_stripped.startswith("("):
        # Ignore CREATE TABLE ... AS SELECT ... without column definition list
        return None
    body, _ = _extract_balanced_parens(after_stripped)
    table = TableDef(name=table_name, schema=schema_name)
    for entry in _split_top_level_commas(body):
        _parse_table_item(entry, table)
    _finalize_table_pk_state(table)
    return table


def _parse_create_index(stmt: str, schema_graph: SchemaGraph) -> None:
    m = re.match(
        r"^CREATE\s+(UNIQUE\s+)?INDEX\s+(?:CONCURRENTLY\s+)?(?:IF\s+NOT\s+EXISTS\s+)?",
        stmt,
        flags=re.IGNORECASE,
    )
    if not m:
        return
    is_unique = bool(m.group(1))
    rest = stmt[m.end() :]
    _, idx_name, after_idx = _parse_qualified_ident(rest)
    on_match = re.match(r"^\s*ON\s+(?:ONLY\s+)?", after_idx, flags=re.IGNORECASE)
    if not on_match:
        return
    after_on = after_idx[on_match.end() :]
    tbl_schema, tbl_name, after_tbl = _parse_qualified_ident(after_on)
    after_tbl_clean = re.sub(r"^\s*USING\s+[A-Za-z0-9_]+\s*", "", after_tbl, flags=re.IGNORECASE).lstrip()
    if not after_tbl_clean.startswith("("):
        return
    inner, _ = _extract_balanced_parens(after_tbl_clean)
    cols = _parse_ident_list(inner)
    if not cols:
        return
    target_tbl = schema_graph.find_table(tbl_name, tbl_schema)
    if target_tbl is not None:
        target_tbl.indexes.append(
            IndexDef(
                name=idx_name,
                table_name=target_tbl.name,
                columns=cols,
                unique=is_unique,
                implicit=False,
            )
        )


def _parse_alter_table(stmt: str, schema_graph: SchemaGraph) -> None:
    m = re.match(
        r"^ALTER\s+TABLE\s+(?:ONLY\s+)?(?:IF\s+EXISTS\s+)?",
        stmt,
        flags=re.IGNORECASE,
    )
    if not m:
        return
    rest = stmt[m.end() :]
    tbl_schema, tbl_name, actions_sql = _parse_qualified_ident(rest)
    target_tbl = schema_graph.find_table(tbl_name, tbl_schema)
    if target_tbl is None:
        return

    for action in _split_top_level_commas(actions_sql):
        act = action.strip()
        add_match = re.match(r"^ADD\s+", act, flags=re.IGNORECASE)
        if not add_match:
            continue
        clause = act[add_match.end() :].lstrip()
        _parse_table_item(clause, target_tbl)
    _finalize_table_pk_state(target_tbl)


def parse_ddl(sql: str, *, dialect: str = "auto", source_name: str = "schema.sql") -> SchemaGraph:
    """Parse PostgreSQL, MySQL, or SQLite DDL SQL text into a normalized SchemaGraph."""
    cleaned = strip_sql_comments(sql)
    resolved_dialect = detect_dialect(cleaned) if dialect == "auto" else dialect.lower()
    if resolved_dialect not in ("postgres", "mysql", "sqlite"):
        resolved_dialect = "postgres"

    graph = SchemaGraph(tables=[], dialect=resolved_dialect, source_name=source_name)
    statements = split_sql_statements(cleaned)

    # Pass 1: Collect CREATE TABLE definitions
    for stmt in statements:
        if re.match(r"^CREATE\s+(?:(?:TEMP|TEMPORARY|UNLOGGED)\s+)?TABLE\b", stmt, flags=re.IGNORECASE):
            tbl = _parse_create_table(stmt)
            if tbl is not None:
                graph.tables.append(tbl)

    # Pass 2: Apply ALTER TABLE and CREATE INDEX statements
    for stmt in statements:
        if re.match(r"^ALTER\s+TABLE\b", stmt, flags=re.IGNORECASE):
            _parse_alter_table(stmt, graph)
        elif re.match(r"^CREATE\s+(?:UNIQUE\s+)?INDEX\b", stmt, flags=re.IGNORECASE):
            _parse_create_index(stmt, graph)

    # Pass 3: Backfill omitted REFERENCES target columns (e.g. REFERENCES organizations ON DELETE CASCADE)
    for tbl in graph.tables:
        for fk in tbl.foreign_keys:
            if not fk.ref_columns:
                ref_tbl = graph.find_table(fk.ref_table, fk.ref_schema)
                if ref_tbl is not None and ref_tbl.primary_key:
                    fk.ref_columns = ref_tbl.primary_key
                else:
                    fk.ref_columns = ("id",)

    return graph


def _quote_sqlite_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def introspect_sqlite_db(db_path: str | Path) -> SchemaGraph:
    """Introspect a live SQLite .db / .sqlite file strictly read-only via PRAGMA catalogs."""
    path_obj = Path(db_path).resolve()
    if not path_obj.is_file():
        raise DdlParseError(f"SQLite database file not found: {Path(db_path).name}")

    encoded_posix = quote(path_obj.as_posix(), safe="/:")
    uri = f"file:{encoded_posix}?mode=ro"
    conn: sqlite3.Connection | None = None
    try:
        try:
            conn = sqlite3.connect(uri, uri=True)
        except sqlite3.OperationalError:
            conn = sqlite3.connect(str(path_obj))
        conn.execute("PRAGMA query_only = ON")

        table_names: list[str] = []
        try:
            rows = conn.execute("PRAGMA table_list").fetchall()
            # PRAGMA table_list columns: (schema, name, type, ncol, wr, strict)
            for row in rows:
                schema_col = str(row[0])
                t_name = str(row[1])
                t_type = str(row[2])
                if schema_col == "main" and t_type == "table" and not t_name.startswith("sqlite_"):
                    table_names.append(t_name)
            table_names.sort()
        except sqlite3.OperationalError:
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
            table_names = [str(r[0]) for r in rows]

        tables: list[TableDef] = []
        for t_name in table_names:
            q_tbl = _quote_sqlite_ident(t_name)
            tbl_def = TableDef(name=t_name)

            # Parse original CREATE TABLE SQL if available to preserve CHECK expressions
            master_row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
                (t_name,),
            ).fetchone()
            parsed_from_sql: TableDef | None = None
            if master_row and isinstance(master_row[0], str) and master_row[0].strip():
                with_parsed = parse_ddl(master_row[0], dialect="sqlite", source_name=path_obj.name)
                parsed_from_sql = with_parsed.find_table(t_name)
                if parsed_from_sql is not None:
                    tbl_def.checks.extend(parsed_from_sql.checks)

            # PRAGMA table_xinfo: (cid, name, type, notnull, dflt_value, pk, hidden)
            pk_pairs: list[tuple[int, str]] = []
            try:
                xinfo_rows = conn.execute(f"PRAGMA table_xinfo({q_tbl})").fetchall()
                use_xinfo = True
            except sqlite3.OperationalError:
                xinfo_rows = conn.execute(f"PRAGMA table_info({q_tbl})").fetchall()
                use_xinfo = False

            for r in xinfo_rows:
                if use_xinfo and int(r[6]) == 1:
                    continue
                c_name = str(r[1])
                c_raw_type = str(r[2]).strip().upper() or "ANY"
                c_base_type = re.sub(r"\(.*\)$", "", c_raw_type).strip() or "ANY"
                notnull = bool(r[3])
                dflt_val = str(r[4]) if r[4] is not None else None
                pk_ord = int(r[5])
                if pk_ord > 0:
                    pk_pairs.append((pk_ord, c_name))

                sql_col = parsed_from_sql.get_column(c_name) if parsed_from_sql is not None else None
                tbl_def.columns.append(
                    ColumnDef(
                        name=c_name,
                        raw_type=c_raw_type,
                        base_type=c_base_type,
                        nullable=not (notnull or pk_ord > 0),
                        primary_key=pk_ord > 0,
                        unique=sql_col.unique if sql_col is not None else False,
                        default=dflt_val,
                        check_expr=sql_col.check_expr if sql_col is not None else None,
                        auto_increment=sql_col.auto_increment if sql_col is not None else False,
                    )
                )

            pk_pairs.sort(key=lambda pair: pair[0])
            tbl_def.primary_key = tuple(col for _, col in pk_pairs)

            # PRAGMA foreign_key_list: (id, seq, table, from, to, on_update, on_delete, match)
            fk_rows = conn.execute(f"PRAGMA foreign_key_list({q_tbl})").fetchall()
            grouped_fks: dict[int, list[tuple[int, str, str, str | None, str, str]]] = {}
            for fkr in fk_rows:
                fk_id = int(fkr[0])
                seq = int(fkr[1])
                ref_tbl = str(fkr[2])
                from_col = str(fkr[3])
                to_col = str(fkr[4]) if fkr[4] is not None else None
                on_upd = str(fkr[5]).upper() if fkr[5] else "NO ACTION"
                on_del = str(fkr[6]).upper() if fkr[6] else "NO ACTION"
                grouped_fks.setdefault(fk_id, []).append((seq, ref_tbl, from_col, to_col, on_upd, on_del))

            for fk_id in sorted(grouped_fks):
                entries = sorted(grouped_fks[fk_id], key=lambda x: x[0])
                ref_tbl = entries[0][1]
                src_cols = tuple(e[2] for e in entries)
                ref_cols_list = [e[3] for e in entries if e[3] is not None]
                on_upd = entries[0][4]
                on_del = entries[0][5]
                tbl_def.foreign_keys.append(
                    ForeignKeyDef(
                        name=f"fk_{t_name}_{fk_id}",
                        source_table=t_name,
                        columns=src_cols,
                        ref_table=ref_tbl,
                        ref_columns=tuple(ref_cols_list),
                        on_delete=on_del,
                        on_update=on_upd,
                    )
                )

            # PRAGMA index_list: (seq, name, unique, origin, partial)
            idx_rows = conn.execute(f"PRAGMA index_list({q_tbl})").fetchall()
            for idxr in idx_rows:
                idx_name = str(idxr[1])
                is_unique = bool(idxr[2])
                origin = str(idxr[3]) if len(idxr) > 3 else "c"
                q_idx = _quote_sqlite_ident(idx_name)
                info_rows = conn.execute(f"PRAGMA index_info({q_idx})").fetchall()
                # PRAGMA index_info: (seqno, cid, name)
                ordered_info = sorted(info_rows, key=lambda item: int(item[0]))
                idx_cols = tuple(str(item[2]) for item in ordered_info if item[2] is not None)
                if idx_cols:
                    is_implicit = origin in ("pk", "u") or idx_name.startswith("sqlite_autoindex_")
                    tbl_def.indexes.append(
                        IndexDef(
                            name=idx_name,
                            table_name=t_name,
                            columns=idx_cols,
                            unique=is_unique,
                            implicit=is_implicit,
                        )
                    )
                    if is_unique and len(idx_cols) == 1 and origin != "pk":
                        col_obj = tbl_def.get_column(idx_cols[0])
                        if col_obj is not None:
                            col_obj.unique = True

            _finalize_table_pk_state(tbl_def)
            tables.append(tbl_def)

        graph = SchemaGraph(tables=tables, dialect="sqlite", source_name=path_obj.name)
        for tbl in graph.tables:
            for fk in tbl.foreign_keys:
                if not fk.ref_columns:
                    target = graph.find_table(fk.ref_table)
                    fk.ref_columns = target.primary_key if (target and target.primary_key) else ("id",)
        return graph
    except sqlite3.DatabaseError as exc:
        raise DdlParseError(f"Failed to introspect SQLite database '{path_obj.name}': {exc}") from exc
    finally:
        if conn is not None:
            conn.close()


def schema_to_dict(schema: SchemaGraph) -> dict[str, Any]:
    """Serialize a SchemaGraph into a JSON-ready dictionary."""
    return {
        "source_name": schema.source_name,
        "dialect": schema.dialect,
        "table_count": len(schema.tables),
        "relationship_count": sum(len(t.foreign_keys) for t in schema.tables),
        "tables": [
            {
                "name": t.name,
                "schema": t.schema,
                "display_name": t.display_name,
                "primary_key": list(t.primary_key),
                "columns": [
                    {
                        "name": c.name,
                        "raw_type": c.raw_type,
                        "base_type": c.base_type,
                        "nullable": c.nullable,
                        "primary_key": c.primary_key,
                        "unique": c.unique,
                        "default": c.default,
                        "check_expr": c.check_expr,
                        "auto_increment": c.auto_increment,
                    }
                    for c in t.columns
                ],
                "foreign_keys": [
                    {
                        "name": fk.name,
                        "columns": list(fk.columns),
                        "ref_schema": fk.ref_schema,
                        "ref_table": fk.ref_table,
                        "ref_columns": list(fk.ref_columns),
                        "on_delete": fk.on_delete,
                        "on_update": fk.on_update,
                    }
                    for fk in t.foreign_keys
                ],
                "indexes": [
                    {
                        "name": idx.name,
                        "columns": list(idx.columns),
                        "unique": idx.unique,
                        "implicit": idx.implicit,
                    }
                    for idx in t.indexes
                ],
            }
            for t in schema.tables
        ],
    }
