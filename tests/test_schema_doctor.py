"""Tests for all 8 Schema Doctor database architecture & performance lint rules (DDL001–DDL008)."""

from __future__ import annotations

from ddlcanvas.ddl_parser import parse_ddl
from ddlcanvas.schema_doctor import Severity, audit_schema


def test_ddl001_unindexed_fk_vs_covered_composite_prefix() -> None:
    sql = """
    CREATE TABLE orgs (id UUID PRIMARY KEY);
    CREATE TABLE users (id UUID PRIMARY KEY);
    CREATE TABLE events (
        id UUID PRIMARY KEY,
        org_id UUID NOT NULL REFERENCES orgs(id),
        actor_id UUID REFERENCES users(id),
        created_at TIMESTAMPTZ NOT NULL
    );
    CREATE INDEX idx_events_org_created ON events (org_id, created_at);
    """
    report = audit_schema(parse_ddl(sql, dialect="postgres"))
    ddl001 = [f for f in report.findings if f.rule_id == "DDL001"]
    assert len(ddl001) == 1
    assert ddl001[0].column == "actor_id"
    assert ddl001[0].severity == Severity.HIGH
    assert ddl001[0].fix_sql == "CREATE INDEX idx_events_actor_id ON events (actor_id);"


def test_ddl002_missing_primary_key() -> None:
    sql = """
    CREATE TABLE raw_events (
        event_name VARCHAR(64) NOT NULL,
        logged_at TIMESTAMPTZ NOT NULL
    );
    """
    report = audit_schema(parse_ddl(sql, dialect="postgres"))
    ddl002 = [f for f in report.findings if f.rule_id == "DDL002"]
    assert len(ddl002) == 1
    assert ddl002[0].severity == Severity.HIGH
    assert "ADD COLUMN id BIGINT PRIMARY KEY" in (ddl002[0].fix_sql or "")


def test_ddl003_broken_foreign_key_table_and_column() -> None:
    sql = """
    CREATE TABLE accounts (id BIGINT PRIMARY KEY);
    CREATE TABLE ledgers (
        id BIGINT PRIMARY KEY,
        account_id BIGINT NOT NULL REFERENCES accounts(nonexistent_col),
        ghost_id BIGINT NOT NULL REFERENCES ghost_table(id)
    );
    CREATE INDEX idx_ledgers_acc ON ledgers (account_id);
    CREATE INDEX idx_ledgers_ghost ON ledgers (ghost_id);
    """
    report = audit_schema(parse_ddl(sql, dialect="postgres"))
    ddl003 = [f for f in report.findings if f.rule_id == "DDL003"]
    assert len(ddl003) == 2
    assert all(f.severity == Severity.CRITICAL for f in ddl003)


def test_ddl004_floating_point_monetary_columns() -> None:
    sql = """
    CREATE TABLE products (
        id BIGINT PRIMARY KEY,
        unit_price DOUBLE PRECISION NOT NULL,
        shipping_fee REAL NOT NULL,
        discount_cents BIGINT NOT NULL,
        exact_amount NUMERIC(12, 2) NOT NULL
    );
    """
    report = audit_schema(parse_ddl(sql, dialect="postgres"))
    ddl004 = [f for f in report.findings if f.rule_id == "DDL004"]
    assert {f.column for f in ddl004} == {"unit_price", "shipping_fee"}
    assert all(f.severity == Severity.HIGH for f in ddl004)


def test_ddl005_circular_fk_cycle_and_deep_cascade_chain() -> None:
    cycle_sql = """
    CREATE TABLE alpha (id INT PRIMARY KEY, beta_id INT);
    CREATE TABLE beta (id INT PRIMARY KEY, alpha_id INT REFERENCES alpha(id));
    ALTER TABLE alpha ADD CONSTRAINT fk_alpha_beta FOREIGN KEY (beta_id) REFERENCES beta(id);
    CREATE INDEX idx_a ON alpha (beta_id);
    CREATE INDEX idx_b ON beta (alpha_id);
    """
    cycle_report = audit_schema(parse_ddl(cycle_sql, dialect="postgres"))
    assert any(f.rule_id == "DDL005" and "Circular" in f.title for f in cycle_report.findings)

    cascade_sql = """
    CREATE TABLE t0 (id INT PRIMARY KEY);
    CREATE TABLE t1 (id INT PRIMARY KEY, t0_id INT NOT NULL REFERENCES t0(id) ON DELETE CASCADE);
    CREATE TABLE t2 (id INT PRIMARY KEY, t1_id INT NOT NULL REFERENCES t1(id) ON DELETE CASCADE);
    CREATE TABLE t3 (id INT PRIMARY KEY, t2_id INT NOT NULL REFERENCES t2(id) ON DELETE CASCADE);
    CREATE INDEX idx_1 ON t1 (t0_id);
    CREATE INDEX idx_2 ON t2 (t1_id);
    CREATE INDEX idx_3 ON t3 (t2_id);
    """
    cascade_report = audit_schema(parse_ddl(cascade_sql, dialect="postgres"))
    cascade_findings = [f for f in cascade_report.findings if f.rule_id == "DDL005"]
    assert len(cascade_findings) == 1
    assert "Depth 3" in cascade_findings[0].title


def test_ddl006_redundant_left_prefix_index_respects_uniqueness() -> None:
    sql = """
    CREATE TABLE subscriptions (
        id UUID PRIMARY KEY,
        org_id UUID NOT NULL,
        external_code VARCHAR(40) NOT NULL,
        status VARCHAR(20) NOT NULL
    );
    CREATE INDEX idx_sub_org ON subscriptions (org_id);
    CREATE INDEX idx_sub_org_status ON subscriptions (org_id, status);
    CREATE UNIQUE INDEX uq_sub_code ON subscriptions (external_code);
    CREATE INDEX idx_sub_code_status ON subscriptions (external_code, status);
    """
    report = audit_schema(parse_ddl(sql, dialect="postgres"))
    ddl006 = [f for f in report.findings if f.rule_id == "DDL006"]
    # idx_sub_org is redundant with idx_sub_org_status, while uq_sub_code enforces narrower uniqueness!
    assert len(ddl006) == 1
    assert ddl006[0].fix_sql == "DROP INDEX idx_sub_org;"


def test_ddl007_wide_table_and_cross_fk_type_mismatch() -> None:
    cols = ",\n".join(f"    c{i} INT NOT NULL DEFAULT 0" for i in range(1, 37))
    sql = f"""
    CREATE TABLE big_parent (id BIGINT PRIMARY KEY);
    CREATE TABLE wide_child (
        id BIGINT PRIMARY KEY,
        parent_id INT NOT NULL REFERENCES big_parent(id),
    {cols}
    );
    CREATE INDEX idx_wide_parent ON wide_child (parent_id);
    """
    report = audit_schema(parse_ddl(sql, dialect="postgres"))
    ddl007 = [f for f in report.findings if f.rule_id == "DDL007"]
    titles = {f.title for f in ddl007}
    assert any("Wide Table" in t for t in titles)
    assert any("Type Mismatch" in t for t in titles)


def test_ddl008_naive_postgres_timestamp_and_raw_password_column() -> None:
    sql = """
    CREATE TABLE accounts (
        id UUID PRIMARY KEY,
        password VARCHAR(255) NOT NULL,
        created_at TIMESTAMP NOT NULL,
        verified_at TIMESTAMPTZ
    );
    """
    pg_report = audit_schema(parse_ddl(sql, dialect="postgres"))
    ddl008 = [f for f in pg_report.findings if f.rule_id == "DDL008"]
    assert {f.column for f in ddl008} == {"password", "created_at"}

    # In SQLite, only the raw 'password' column should trigger DDL008
    sqlite_report = audit_schema(parse_ddl(sql, dialect="sqlite"))
    sqlite_008 = [f for f in sqlite_report.findings if f.rule_id == "DDL008"]
    assert [f.column for f in sqlite_008] == ["password"]


def test_perfect_schema_scores_100_a_plus() -> None:
    sql = """
    CREATE TABLE orgs (
        id UUID PRIMARY KEY,
        created_at TIMESTAMPTZ NOT NULL
    );
    CREATE TABLE members (
        id UUID PRIMARY KEY,
        org_id UUID NOT NULL REFERENCES orgs(id) ON DELETE RESTRICT,
        password_hash TEXT NOT NULL,
        credit_cents BIGINT NOT NULL DEFAULT 0,
        created_at TIMESTAMPTZ NOT NULL
    );
    CREATE INDEX idx_members_org_id ON members (org_id);
    """
    report = audit_schema(parse_ddl(sql, dialect="postgres"))
    assert report.findings == []
    assert report.score == 100
    assert report.grade == "A+"
    assert not report.should_fail("low")
