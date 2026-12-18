# AGENTS.md — Coding Agent Guide for `ddlcanvas`

## Overview
`ddlcanvas` is a zero-dependency Python (`>=3.10`) CLI, Python library, Browser ER Canvas Studio, and `stdio` MCP server for turning SQL DDL (`.sql` — PostgreSQL, MySQL, SQLite) or live SQLite `.db` databases into animated dark-mode SVG ER diagrams, Schema Doctor lint audits (`DDL001`–`DDL008`), and deterministic FK-valid synthetic seed data.

## Repository Layout
- `pyproject.toml`: Hatchling build config, strict `mypy` (`3.10`), `ruff`, and `pytest` settings.
- `src/ddlcanvas/ddl_parser.py`: Multi-dialect zero-dep SQL DDL parser, live SQLite `PRAGMA` introspector, TOML config loader, and 7-table SaaS demo schema.
- `src/ddlcanvas/schema_doctor.py`: 8 database architecture & performance lint rules (`DDL001`–`DDL008`), health scoring, and SQL auto-remediation generator.
- `src/ddlcanvas/layout_svg.py`: Sugiyama layered topological layout, barycenter crossing minimization, CSS-animated dark-glass SVG renderer (`midnight`, `emerald`, `blueprint`), Mermaid `erDiagram`, and DBML exporters.
- `src/ddlcanvas/seed_synth.py`: Deterministic Kahn topological seed synthesizer (`generate_seed_sql`, `generate_seed_jsonl`).
- `src/ddlcanvas/studio_server.py`: Local `127.0.0.1` interactive Browser Drag-Zoom-Pan ER Canvas & Live DDL Editor plus `--export-html`.
- `src/ddlcanvas/mcp_server.py`: Stdio JSON-RPC 2.0 MCP server (`schema_inspect_erd`, `schema_audit_health`, `schema_generate_seed`).
- `src/ddlcanvas/cli.py`: CLI entry point (`ddlcanvas render`, `audit`, `seed`, `studio`, `mcp`).
- `tests/`: Cross-platform `pytest` test suite.

## Engineering Rules
- **Zero runtime dependencies** on Python 3.11+ (stdlib only; `tomli` backport on `<3.11`).
- **Cross-platform SQLite cleanup**: Always close `sqlite3.Connection` instances inside `finally:` blocks so Windows temporary `.db` files never fail cleanup with `PermissionError`.
- **Security & Privacy**: Bind Web Studio strictly to `127.0.0.1` by default, open `.db` files read-only (`PRAGMA query_only = ON`), and never embed local usernames, hostnames, or home paths.

## Verification Commands
```bash
ruff check src tests
mypy --strict --python-version 3.10 -p ddlcanvas
pytest -v
```
