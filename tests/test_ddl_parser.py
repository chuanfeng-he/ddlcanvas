"""Tests for multi-dialect SQL DDL parsing, live SQLite PRAGMA introspection, and TOML config."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from ddlcanvas.ddl_parser import (
    DdlParseError,
    introspect_sqlite_db,
    load_demo_schema,
    load_project_config,
    load_schema,
    parse_ddl,
)


def test_postgres_ddl_with_schemas_dollar_quotes_and_alter_fk() -> None:
    sql = """
    -- Trigger function with semicolons inside dollar-quoted body
    CREATE OR REPLACE FUNCTION touch_updated_at() RETURNS trigger AS $$
    BEGIN
        NEW.updated_at := NOW();
        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql;

    CREATE TABLE public.tenants (
        id UUID PRIMARY KEY,
        slug CHARACTER VARYING(64) NOT NULL UNIQUE,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT (now())
    );

    CREATE TABLE billing."customer_orders" (
        order_id BIGSERIAL PRIMARY KEY,
        tenant_id UUID NOT NULL,
        total_cents BIGINT NOT NULL DEFAULT 0 CHECK (total_cents >= 0)
    );

    ALTER TABLE ONLY billing."customer_orders"
        ADD CONSTRAINT fk_orders_tenant
        FOREIGN KEY (tenant_id) REFERENCES public.tenants (id) ON DELETE CASCADE;

    CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_orders_tenant ON billing."customer_orders" USING btree (tenant_id);
    """
    schema = parse_ddl(sql)
    assert schema.dialect == "postgres"
    assert len(schema.tables) == 2

    tenants = schema.find_table("tenants")
    orders = schema.find_table("customer_orders", "billing")
    assert tenants is not None
    assert orders is not None
    assert tenants.display_name == "tenants"
    assert orders.display_name == "billing.customer_orders"

    assert tenants.primary_key == ("id",)
    slug_col = tenants.get_column("slug")
    assert slug_col is not None and slug_col.unique and not slug_col.nullable

    assert len(orders.foreign_keys) == 1
    fk = orders.foreign_keys[0]
    assert fk.columns == ("tenant_id",)
    assert fk.ref_table == "tenants"
    assert fk.ref_columns == ("id",)
    assert fk.on_delete == "CASCADE"
    assert any(not idx.implicit and idx.name == "idx_orders_tenant" for idx in orders.indexes)


def test_mysql_ddl_backticks_inline_keys_and_unsigned() -> None:
    sql = """
    # MySQL 8.0 schema dump
    /* Header block comment */
    CREATE TABLE `merchants` (
        `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        `code` VARCHAR(32) NOT NULL,
        PRIMARY KEY (`id`),
        UNIQUE KEY `uq_merchants_code` (`code`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

    CREATE TABLE `payouts` (
        `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        `merchant_id` BIGINT UNSIGNED NOT NULL,
        `amount_cents` BIGINT NOT NULL DEFAULT 0,
        KEY `idx_payouts_merchant` (`merchant_id`),
        CONSTRAINT `fk_payouts_merchant` FOREIGN KEY (`merchant_id`)
            REFERENCES `merchants` (`id`) ON DELETE RESTRICT ON UPDATE CASCADE
    ) ENGINE=InnoDB;
    """
    schema = parse_ddl(sql)
    assert schema.dialect == "mysql"
    assert len(schema.tables) == 2

    merchants = schema.find_table("merchants")
    payouts = schema.find_table("payouts")
    assert merchants is not None and payouts is not None
    id_col = merchants.get_column("id")
    assert id_col is not None and id_col.auto_increment and id_col.primary_key
    assert len(payouts.foreign_keys) == 1
    assert payouts.foreign_keys[0].on_delete == "RESTRICT"
    assert payouts.foreign_keys[0].on_update == "CASCADE"
    assert any(idx.name == "idx_payouts_merchant" and not idx.implicit for idx in payouts.indexes)


def test_live_sqlite_db_introspection_and_windows_safe_cleanup(tmp_path: Path) -> None:
    db_file = tmp_path / "app_live.sqlite"
    conn = sqlite3.connect(str(db_file))
    try:
        conn.executescript(
            """
            PRAGMA foreign_keys = ON;
            CREATE TABLE teams (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE
            );
            CREATE TABLE memberships (
                team_id INTEGER NOT NULL,
                member_email TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'engineer' CHECK (role IN ('lead', 'engineer')),
                PRIMARY KEY (team_id, member_email),
                FOREIGN KEY (team_id) REFERENCES teams(id) ON DELETE CASCADE
            );
            CREATE INDEX idx_memberships_role ON memberships (role);
            """
        )
        conn.commit()
    finally:
        conn.close()

    schema = load_schema(db_file)
    assert schema.dialect == "sqlite"
    assert len(schema.tables) == 2

    teams = schema.find_table("teams")
    memberships = schema.find_table("memberships")
    assert teams is not None and memberships is not None
    assert memberships.primary_key == ("team_id", "member_email")
    assert len(memberships.foreign_keys) == 1
    assert memberships.foreign_keys[0].ref_table == "teams"
    assert memberships.foreign_keys[0].on_delete == "CASCADE"
    assert any(idx.name == "idx_memberships_role" and not idx.implicit for idx in memberships.indexes)

    # Verify Windows-safe handle closure: unlinking the .sqlite file immediately succeeds
    introspected_again = introspect_sqlite_db(db_file)
    assert len(introspected_again.tables) == 2
    db_file.unlink()
    assert not db_file.exists()


def test_demo_schema_and_toml_config(tmp_path: Path) -> None:
    demo = load_demo_schema()
    assert len(demo.tables) == 7
    expected = {"organizations", "users", "agents", "invoices", "api_keys", "runs", "audit_logs"}
    assert {t.name for t in demo.tables} == expected

    (tmp_path / ".ddlcanvas.toml").write_text(
        'theme = "emerald"\ndialect = "postgres"\nfail_on = "high"\nignore_rules = ["ddl008"]\n',
        encoding="utf-8",
    )
    cfg = load_project_config(tmp_path)
    assert cfg.theme == "emerald"
    assert cfg.dialect == "postgres"
    assert cfg.fail_on == "high"
    assert cfg.ignore_rules == ("DDL008",)


def test_missing_file_raises_ddl_parse_error(tmp_path: Path) -> None:
    with pytest.raises(DdlParseError):
        load_schema(tmp_path / "nonexistent.sql")
