"""Tests for Sugiyama ER layout, XML-valid animated SVG/Mermaid/DBML rendering, and real SQLite FK seeding."""

from __future__ import annotations

import json
import sqlite3
import xml.etree.ElementTree as ET

import pytest

from ddlcanvas.ddl_parser import load_demo_schema, parse_ddl
from ddlcanvas.layout_svg import compute_layout, render_dbml, render_erd_svg, render_mermaid
from ddlcanvas.seed_synth import generate_seed_jsonl, generate_seed_sql, topological_sort_tables


@pytest.mark.parametrize("theme", ["midnight", "emerald", "blueprint"])
def test_render_erd_svg_is_well_formed_xml_across_all_themes(theme: str) -> None:
    schema = load_demo_schema()
    svg_text = render_erd_svg(schema, theme=theme, animate=True)
    root = ET.fromstring(svg_text)
    assert root.tag.endswith("svg")
    assert "@keyframes ddlDataflow" in svg_text
    assert "organizations" in svg_text
    assert "audit_logs" in svg_text


def test_sugiyama_layering_orders_parents_left_of_children() -> None:
    schema = load_demo_schema()
    layout = compute_layout(schema)
    org_box = layout.boxes["organizations"]
    users_box = layout.boxes["users"]
    runs_box = layout.boxes["runs"]
    assert org_box.layer == 0
    assert users_box.layer == 1
    assert runs_box.layer == 2
    assert org_box.x < users_box.x < runs_box.x


def test_svg_escapes_hostile_identifiers_and_handles_cycles() -> None:
    sql = """
    CREATE TABLE "a<script>&b" (
        "id<1>" INT PRIMARY KEY,
        peer_id INT
    );
    CREATE TABLE peer (
        id INT PRIMARY KEY,
        back_id INT REFERENCES "a<script>&b"("id<1>")
    );
    ALTER TABLE "a<script>&b" ADD FOREIGN KEY (peer_id) REFERENCES peer(id);
    """
    schema = parse_ddl(sql)
    svg = render_erd_svg(schema, animate=False)
    assert "<script>" not in svg
    assert "@keyframes" not in svg
    ET.fromstring(svg)


def test_mermaid_and_dbml_exports() -> None:
    schema = load_demo_schema()
    mmd = render_mermaid(schema)
    assert mmd.startswith("erDiagram")
    assert "organizations ||--|{ users" in mmd
    assert "users ||--o{ runs" in mmd

    dbml = render_dbml(schema)
    assert "Table organizations {" in dbml
    assert "Ref: users.org_id > organizations.id [delete: cascade]" in dbml
    assert "Indexes {" in dbml


def test_seed_synth_executes_cleanly_in_sqlite_with_foreign_keys_enforced() -> None:
    ddl = """
    CREATE TABLE departments (
        id INTEGER PRIMARY KEY,
        slug VARCHAR(32) NOT NULL UNIQUE,
        name VARCHAR(80) NOT NULL
    );

    CREATE TABLE employees (
        id INTEGER PRIMARY KEY,
        dept_id INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
        manager_id INTEGER REFERENCES employees(id) ON DELETE SET NULL,
        email VARCHAR(120) NOT NULL UNIQUE,
        role VARCHAR(24) NOT NULL CHECK (role IN ('lead', 'staff', 'intern')),
        is_active BOOLEAN NOT NULL DEFAULT 1
    );

    CREATE TABLE expense_claims (
        id INTEGER PRIMARY KEY,
        employee_id INTEGER NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
        amount_cents INTEGER NOT NULL,
        status VARCHAR(20) NOT NULL CHECK (status IN ('submitted', 'approved', 'paid')),
        created_at TEXT NOT NULL
    );
    """
    # Place child table first in DDL to verify Kahn topological sort reorders parents first!
    shuffled_ddl = "\n\n".join(reversed([blk.strip() for blk in ddl.strip().split("\n\n")]))
    schema = parse_ddl(shuffled_ddl, dialect="sqlite")

    ordered, has_cycle = topological_sort_tables(schema)
    assert not has_cycle
    assert [t.name for t in ordered] == ["departments", "employees", "expense_claims"]

    seed_sql_a = generate_seed_sql(schema, rows_per_table=8, seed=99)
    seed_sql_b = generate_seed_sql(schema, rows_per_table=8, seed=99)
    assert seed_sql_a == seed_sql_b

    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.executescript(ddl)
        conn.executescript(seed_sql_a)
        fk_violations = conn.execute("PRAGMA foreign_key_check;").fetchall()
        assert fk_violations == []
        for tbl_name in ("departments", "employees", "expense_claims"):
            count = conn.execute(f"SELECT COUNT(*) FROM {tbl_name}").fetchone()[0]
            assert count == 8
    finally:
        conn.close()

    jsonl_lines = generate_seed_jsonl(schema, rows_per_table=3, seed=99).splitlines()
    assert len(jsonl_lines) == 9
    first_rec = json.loads(jsonl_lines[0])
    assert first_rec["_table"] == "departments"
    assert "slug" in first_rec["row"]
