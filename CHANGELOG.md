# Changelog

All notable changes to `ddlcanvas` will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - 2026-12-18

### Added
- **Multi-Dialect Zero-Dependency DDL & SQLite Introspector (`ddl_parser`)**: Parses PostgreSQL, MySQL, and SQLite `CREATE TABLE`, inline & table-level `PRIMARY KEY` / `FOREIGN KEY` / `UNIQUE` / `CHECK` / `DEFAULT`, `CREATE [UNIQUE] INDEX`, and `ALTER TABLE ... ADD CONSTRAINT ... FOREIGN KEY`, plus direct read-only `.db` / `.sqlite` introspection via SQLite `PRAGMA` catalogs.
- **Schema Doctor (`DDL001`–`DDL008`)**: Audits schemas for unindexed foreign keys (`DDL001`), missing primary keys (`DDL002`), broken foreign-key targets (`DDL003`), floating-point monetary columns (`DDL004`), circular FK cycles & deep `ON DELETE CASCADE` chains (`DDL005`), redundant prefix indexes (`DDL006`), wide tables & cross-FK ID type mismatches (`DDL007`), and naive Postgres timestamps & raw password columns (`DDL008`), generating ready-to-run remediation SQL.
- **Sugiyama Layered Topological ER-Diagram Renderer (`layout_svg`)**: Renders CSS-animated dark-glass vector SVG diagrams (`midnight`, `emerald`, `blueprint` themes) with crow's-foot cardinality markers, `PK`/`FK` badges, Mermaid `erDiagram`, and DBML exports.
- **Topological Synthetic Seed Generator (`seed_synth`)**: Generates deterministic, referentially valid `INSERT` SQL and JSONL seed datasets ordered via Kahn topological sorting.
- **Interactive Browser Schema Canvas (`ddlcanvas studio`) & Static Exporter (`--export-html`)**: Drag-zoom-pan ER canvas, live SQL DDL split-editor, hover FK lineage spotlight, 1-click Doctor SQL fix application, and seed preview.
- **Built-in `stdio` MCP Server (`ddlcanvas mcp`)**: Exposes `schema_inspect_erd`, `schema_audit_health`, and `schema_generate_seed` over JSON-RPC 2.0 (`Content-Length` and NDJSON framing).
- **Composite GitHub Action (`action.yml`)**: Auto-regenerates SVG/Mermaid/DBML schema diagrams and enforces Schema Doctor gates in CI.
