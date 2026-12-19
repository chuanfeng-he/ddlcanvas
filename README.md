<div align="center">

# `ddlcanvas`

**Turn any SQL DDL (`.sql` — Postgres, MySQL, SQLite) or live SQLite `.db` into a dark-mode animated SVG ER diagram, interactive Browser Schema Canvas, missing-index & FK doctor, topological synthetic seed generator, and `stdio` MCP Server — zero dependencies.**

[![Schema Verified](assets/badge.svg)](https://github.com/chuanfeng-he/ddlcanvas)
[![CI](https://github.com/chuanfeng-he/ddlcanvas/actions/workflows/ci.yml/badge.svg)](https://github.com/chuanfeng-he/ddlcanvas/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-38bdf8.svg)](https://www.python.org/)
[![Zero Dependencies](https://img.shields.io/badge/dependencies-0-10b981.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-818cf8.svg)](LICENSE)

[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-chuanfeng-he-ddlcanvas-c7cf03f9/badge.svg)](https://www.tensorblock.co/mcp/servers/github-chuanfeng-he-ddlcanvas-c7cf03f9)

[**English**](README.md) | [**简体中文**](README.zh-CN.md)

</div>

<p align="center">
  <img src="assets/demo.svg" alt="ddlcanvas Animated Dark-Glass SVG ER Diagram (7-Table SaaS Schema)" width="100%" />
</p>

> *The hero diagram above (`assets/demo.svg`) is rendered directly by `ddlcanvas render --demo` — pure vector SVG + CSS `@keyframes` dataflow pulses along foreign-key curves, rendering natively inside GitHub `README.md` with zero JavaScript.*

---

## Why `ddlcanvas`?

Database schemas rot silently when ER diagrams require heavyweight GUI clients, JVM graphviz toolchains, or live database credentials:

1. **Sugiyama Layered Animated SVG ER Diagrams**: Automatically orders parent root tables to child fact/junction tables, minimizes edge crossings via barycenter sweeps, draws crow's-foot (`1 ──< *`) cardinality markers, `PK` gold badges, and `FK` cyan badges (`--theme midnight | emerald | blueprint`), and exports **Mermaid `erDiagram`** and **DBML**.
2. **Multi-Dialect DDL + Live SQLite `.db` Introspection**: Parses raw PostgreSQL, MySQL, and SQLite `.sql` migrations (`CREATE TABLE`, inline/table `PRIMARY KEY` & `FOREIGN KEY`, `CREATE INDEX`, `ALTER TABLE ... ADD CONSTRAINT`) **and** introspects live `.db` / `.sqlite` files strictly read-only via `PRAGMA table_list`, `table_xinfo`, `foreign_key_list`, and `index_list`.
3. **Schema Doctor (`DDL001`–`DDL008`)**: Catches production killers before migration — unindexed foreign keys causing full-table lock scans, floating-point currency columns, broken FK targets, deep `ON DELETE CASCADE` chains, and redundant prefix indexes — outputting exact `CREATE INDEX` / `ALTER TABLE` remediation SQL.
4. **Deterministic Topological Seed Synth**: Orders tables via Kahn's topological sort and generates realistic, referentially valid `INSERT` SQL or JSONL datasets (`email`, `uuid`, `amount_cents`, `status` respecting `CHECK (... IN (...))` constraints).
5. **Interactive Browser ER Studio + `stdio` MCP Server**: Launch a split-screen Live SQL DDL Editor & Drag-Zoom-Pan ER Canvas on `127.0.0.1` (or export a single-file `--export-html canvas.html`), and give Claude Code, Cursor, or Codex instant schema tools via `ddlcanvas mcp`.

---

## 30-Second Quickstart

```bash
# Install (zero runtime dependencies on Python 3.11+)
pip install ddlcanvas

# Or run instantly without installing via uvx / pipx:
uvx ddlcanvas render --demo -o erd.svg
```

### 1. Render Animated SVG, Mermaid, or DBML

```bash
# Render dark-mode animated SVG from PostgreSQL / MySQL / SQLite DDL or a live .db file
ddlcanvas render schema.sql -o docs/schema.svg --theme midnight
ddlcanvas render app.sqlite -o docs/app_erd.svg --theme emerald

# Export Mermaid erDiagram or DBML
ddlcanvas render schema.sql --format mermaid -o docs/schema.mmd
ddlcanvas render schema.sql --format dbml -o docs/schema.dbml
```

### 2. Audit Schema Health & Auto-Generate Fix SQL (`DDL001`–`DDL008`)

```bash
ddlcanvas audit --demo
```

```text
ddlcanvas Schema Doctor — demo_saas.sql (postgres)
Tables: 7 | Foreign Keys: 10 | Health Score: 80/100 (B)
--------------------------------------------------------------------------
[HIGH] DDL001 (runs.user_id): Unindexed Foreign Key Column
  Why: Foreign key (user_id)->'users' has no covering left-prefix index, causing full-table scans on parent DELETE/UPDATE locks and slow JOINs.
  Fix: CREATE INDEX idx_runs_user_id ON runs (user_id);
[HIGH] DDL004 (runs.cost_usd): Floating-Point Monetary Column
  Why: Monetary column 'runs.cost_usd' uses binary float 'REAL', causing IEEE-754 rounding errors; use NUMERIC or integer cents.
  Fix: ALTER TABLE runs ALTER COLUMN cost_usd TYPE NUMERIC(12, 4);
```

```bash
# Fail CI if any HIGH or CRITICAL finding is detected, or emit pure fix SQL
ddlcanvas audit migrations/schema.sql --fail-on high
ddlcanvas audit migrations/schema.sql --format sql > migrations/fix_indexes.sql
```

### 3. Generate Topological Synthetic Seed Data

```bash
# Deterministic FK-valid transactional SQL INSERTs or JSONL
ddlcanvas seed schema.sql --rows 10 --seed 42 -o seed.sql
ddlcanvas seed app.db --rows 25 --format jsonl -o seed.jsonl
```

### 4. Launch Interactive Browser ER Canvas (`studio`)

```bash
# Live localhost split-pane DDL editor + drag-zoom-pan SVG canvas + 1-click Doctor fixes
ddlcanvas studio schema.sql

# Or export a zero-server standalone HTML canvas artifact for PRs and docs
ddlcanvas studio --demo --export-html canvas.html
```

---

## Schema Doctor Rule Reference (`DDL001`–`DDL008`)

| Rule | Severity | Check | Auto-Remediation / Guidance |
| :--- | :---: | :--- | :--- |
| **`DDL001`** | `HIGH` | **Unindexed Foreign Key Column** | Emits exact `CREATE INDEX idx_<table>_<cols> ON <table> (<cols>);` to prevent parent `DELETE`/`UPDATE` full-table scans. |
| **`DDL002`** | `HIGH` | **Table Missing `PRIMARY KEY`** | Emits `ALTER TABLE ... ADD PRIMARY KEY` to ensure row identity and replication safety. |
| **`DDL003`** | `CRITICAL` | **Broken Foreign Key Target** | Flags FKs pointing to nonexistent target tables, nonexistent columns, or mismatched column arity. |
| **`DDL004`** | `HIGH` | **Floating-Point Monetary Column** | Flags `FLOAT`/`REAL`/`DOUBLE` on `price`, `amount`, `balance`, `cost`, `fee` columns; recommends `NUMERIC` or integer cents. |
| **`DDL005`** | `MEDIUM` | **Circular FK Cycle / Deep `CASCADE`** | Detects multi-table / `NOT NULL` self FK cycles and `ON DELETE CASCADE` chains of depth ≥ 3 hops. |
| **`DDL006`** | `MEDIUM` | **Redundant Left-Prefix Index** | Flags explicit index `A` when it duplicates or is a strict left-prefix of index `B` on the same table (`DROP INDEX`). |
| **`DDL007`** | `LOW` | **Wide Table / Cross-FK ID Mismatch** | Flags tables with >35 columns and FK type mismatches across boundaries (e.g., `INT` referencing `BIGINT` or `UUID`). |
| **`DDL008`** | `LOW` | **Naive Postgres Timestamp / Raw Password** | Flags `TIMESTAMP` without `TIMESTAMPTZ` in PostgreSQL and raw `password` column names instead of `password_hash`. |

---

## Built-in `stdio` MCP Server for AI Coding Agents

Give Claude Code, Cursor, Windsurf, or any MCP client zero-dependency schema introspection, health auditing, and seed synthesis over `stdio` (supports both `Content-Length` and NDJSON framing):

```json
{
  "mcpServers": {
    "ddlcanvas": {
      "command": "ddlcanvas",
      "args": ["mcp"]
    }
  }
}
```

Exposed MCP tools:
- `schema_inspect_erd`: Parse `.sql` DDL or live `.db` files and return topological table order, FK graph, and `mermaid` / `dbml` / `svg` / `json` diagrams.
- `schema_audit_health`: Run `DDL001`–`DDL008` checks and return health score, grade, and consolidated `fix_sql`.
- `schema_generate_seed`: Synthesize deterministic, referentially valid `sql` or `jsonl` seed records.

---

## GitHub Action: Auto-Update `docs/schema.svg` & Gate PRs

```yaml
- name: Render ER Diagram & Audit Schema
  uses: chuanfeng-he/ddlcanvas@v0.1.0
  with:
    input: db/schema.sql
    output: docs/schema.svg
    theme: midnight
    fail-on: high
```

---

## Python Library API

```python
from ddlcanvas import audit_schema, generate_seed_sql, parse_ddl, render_erd_svg

schema = parse_ddl(open("schema.sql", encoding="utf-8").read())
svg = render_erd_svg(schema, theme="emerald")
report = audit_schema(schema)
seed_sql = generate_seed_sql(schema, rows_per_table=10, seed=42)
```

---

## Configuration (`.ddlcanvas.toml` or `pyproject.toml`)

```toml
[tool.ddlcanvas]
theme = "midnight"          # midnight | emerald | blueprint
dialect = "auto"            # auto | postgres | mysql | sqlite
fail_on = "high"            # critical | high | medium | low | none
ignore_rules = ["DDL008"]
```

## License

Released under the [MIT License](LICENSE).
