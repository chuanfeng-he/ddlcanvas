"""ddlcanvas — Zero-dependency SQL DDL & SQLite ER diagram renderer, Schema Doctor, Seed Synth, Web Studio, and MCP server."""

from __future__ import annotations

from ddlcanvas.ddl_parser import (
    DEMO_SCHEMA_DDL,
    CheckConstraintDef,
    ColumnDef,
    DdlCanvasConfig,
    DdlParseError,
    ForeignKeyDef,
    IndexDef,
    SchemaGraph,
    TableDef,
    introspect_sqlite_db,
    load_demo_schema,
    load_project_config,
    load_schema,
    parse_ddl,
    schema_to_dict,
)
from ddlcanvas.layout_svg import (
    THEMES,
    LayoutGraph,
    render_dbml,
    render_erd_svg,
    render_mermaid,
)
from ddlcanvas.schema_doctor import (
    AuditReport,
    DoctorFinding,
    Severity,
    audit_schema,
)
from ddlcanvas.seed_synth import (
    generate_seed_jsonl,
    generate_seed_rows,
    generate_seed_sql,
    topological_sort_tables,
)

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "AuditReport",
    "CheckConstraintDef",
    "ColumnDef",
    "DEMO_SCHEMA_DDL",
    "DdlCanvasConfig",
    "DdlParseError",
    "DoctorFinding",
    "ForeignKeyDef",
    "IndexDef",
    "LayoutGraph",
    "SchemaGraph",
    "Severity",
    "THEMES",
    "TableDef",
    "audit_schema",
    "generate_seed_jsonl",
    "generate_seed_rows",
    "generate_seed_sql",
    "introspect_sqlite_db",
    "load_demo_schema",
    "load_project_config",
    "load_schema",
    "parse_ddl",
    "render_dbml",
    "render_erd_svg",
    "render_mermaid",
    "schema_to_dict",
    "topological_sort_tables",
]
