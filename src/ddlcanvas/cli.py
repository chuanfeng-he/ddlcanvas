"""Command-line interface for ddlcanvas (render, audit, seed, studio, mcp)."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from ddlcanvas import __version__
from ddlcanvas.ddl_parser import (
    DEMO_SCHEMA_DDL,
    DdlCanvasConfig,
    DdlParseError,
    SchemaGraph,
    load_project_config,
    load_schema,
    schema_to_dict,
)
from ddlcanvas.layout_svg import render_dbml, render_erd_svg, render_mermaid
from ddlcanvas.mcp_server import serve_mcp_stdio
from ddlcanvas.schema_doctor import audit_schema
from ddlcanvas.seed_synth import generate_seed_jsonl, generate_seed_sql
from ddlcanvas.studio_server import (
    export_studio_html,
    reconstruct_ddl_from_schema,
    run_studio_server,
)

_SUBCOMMANDS = frozenset({"render", "audit", "seed", "studio", "mcp"})


def _build_parser(cfg: DdlCanvasConfig) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ddlcanvas",
        description=(
            "Turn any SQL DDL (.sql — Postgres, MySQL, SQLite) or live SQLite .db into a "
            "dark-mode animated SVG ER diagram, Browser Schema Canvas, missing-index & FK doctor, "
            "topological synthetic seed generator, and stdio MCP server."
        ),
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"ddlcanvas {__version__}",
    )

    subparsers = parser.add_subparsers(dest="subcommand")

    # 1. render
    p_render = subparsers.add_parser(
        "render",
        help="Render an animated dark-mode SVG ER diagram, Mermaid erDiagram, DBML, or JSON.",
    )
    p_render.add_argument("input", nargs="?", help="Path to .sql DDL file, .db/.sqlite file, or '-' for stdin.")
    p_render.add_argument("--demo", action="store_true", help="Use the built-in 7-table SaaS & Billing demo schema.")
    p_render.add_argument("-o", "--output", help="Write diagram output to file instead of stdout.")
    p_render.add_argument(
        "-f",
        "--format",
        choices=("svg", "mermaid", "dbml", "json"),
        default="svg",
        help="Output diagram format (default: svg).",
    )
    p_render.add_argument(
        "--theme",
        choices=("midnight", "emerald", "blueprint"),
        default=cfg.theme,
        help=f"SVG visual theme (default: {cfg.theme}).",
    )
    p_render.add_argument(
        "--dialect",
        choices=("auto", "postgres", "mysql", "sqlite"),
        default=cfg.dialect,
        help=f"SQL dialect override (default: {cfg.dialect}).",
    )
    p_render.add_argument(
        "--no-animate",
        action="store_true",
        help="Disable CSS @keyframes dataflow animation on FK bezier curves.",
    )
    p_render.add_argument("--title", help="Custom banner title for SVG ER diagram.")

    # 2. audit
    p_audit = subparsers.add_parser(
        "audit",
        help="Run Schema Doctor (DDL001–DDL008) to detect missing FK indexes and design flaws.",
    )
    p_audit.add_argument("input", nargs="?", help="Path to .sql DDL file, .db/.sqlite file, or '-' for stdin.")
    p_audit.add_argument("--demo", action="store_true", help="Audit the built-in 7-table SaaS & Billing demo schema.")
    p_audit.add_argument(
        "-f",
        "--format",
        choices=("text", "json", "sql"),
        default="text",
        help="Audit output format: text report, json, or remediation sql only (default: text).",
    )
    p_audit.add_argument(
        "--dialect",
        choices=("auto", "postgres", "mysql", "sqlite"),
        default=cfg.dialect,
        help=f"SQL dialect override (default: {cfg.dialect}).",
    )
    p_audit.add_argument(
        "--fail-on",
        choices=("critical", "high", "medium", "low", "none"),
        default=cfg.fail_on,
        help=f"Exit with code 1 if findings meet or exceed severity (default: {cfg.fail_on}).",
    )
    p_audit.add_argument(
        "--ignore",
        default="",
        help="Comma-separated rule IDs to skip (e.g. DDL007,DDL008).",
    )

    # 3. seed
    p_seed = subparsers.add_parser(
        "seed",
        help="Generate deterministic, FK-order-sorted synthetic seed SQL or JSONL.",
    )
    p_seed.add_argument("input", nargs="?", help="Path to .sql DDL file, .db/.sqlite file, or '-' for stdin.")
    p_seed.add_argument("--demo", action="store_true", help="Generate seed data for the 7-table SaaS demo schema.")
    p_seed.add_argument("--rows", type=int, default=5, help="Rows to synthesize per table (default: 5).")
    p_seed.add_argument("--seed", type=int, default=42, help="Deterministic integer PRNG seed (default: 42).")
    p_seed.add_argument(
        "-f",
        "--format",
        choices=("sql", "jsonl"),
        default="sql",
        help="Output seed format: transactional SQL INSERTs or JSONL (default: sql).",
    )
    p_seed.add_argument(
        "--dialect",
        choices=("auto", "postgres", "mysql", "sqlite"),
        default=cfg.dialect,
        help=f"SQL dialect override (default: {cfg.dialect}).",
    )
    p_seed.add_argument("-o", "--output", help="Write seed data to file instead of stdout.")

    # 4. studio
    p_studio = subparsers.add_parser(
        "studio",
        help="Launch interactive Browser Drag-Zoom-Pan ER Canvas & Live DDL Editor (or --export-html).",
    )
    p_studio.add_argument("input", nargs="?", help="Path to .sql DDL file or .db/.sqlite file.")
    p_studio.add_argument("--demo", action="store_true", help="Launch Studio preloaded with the 7-table SaaS demo.")
    p_studio.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1).")
    p_studio.add_argument("--port", type=int, default=8765, help="Bind TCP port (default: 8765).")
    p_studio.add_argument(
        "--theme",
        choices=("midnight", "emerald", "blueprint"),
        default=cfg.theme,
        help=f"Initial SVG theme (default: {cfg.theme}).",
    )
    p_studio.add_argument(
        "--dialect",
        choices=("auto", "postgres", "mysql", "sqlite"),
        default=cfg.dialect,
        help=f"SQL dialect override (default: {cfg.dialect}).",
    )
    p_studio.add_argument("--no-browser", action="store_true", help="Do not auto-open browser tab.")
    p_studio.add_argument(
        "--export-html",
        help="Export a standalone single-file interactive HTML canvas instead of starting a server.",
    )

    # 5. mcp
    p_mcp = subparsers.add_parser(
        "mcp",
        help="Start the built-in stdio JSON-RPC 2.0 MCP server for AI coding agents.",
    )
    p_mcp.add_argument("input", nargs="?", help="Optional preloaded .sql or .db/.sqlite file.")
    p_mcp.add_argument("--demo", action="store_true", help="Preload the 7-table SaaS demo schema.")
    p_mcp.add_argument(
        "--dialect",
        choices=("auto", "postgres", "mysql", "sqlite"),
        default=cfg.dialect,
        help=f"SQL dialect override (default: {cfg.dialect}).",
    )

    return parser


def _load_cli_input(
    input_arg: str | None,
    *,
    demo: bool,
    dialect: str,
) -> tuple[SchemaGraph, str]:
    """Load SchemaGraph and editable DDL text from CLI positional input, '-', or --demo."""
    if demo:
        schema = load_schema(demo=True)
        return schema, DEMO_SCHEMA_DDL

    if input_arg == "-":
        stdin_sql = sys.stdin.read()
        schema = load_schema(ddl_text=stdin_sql, dialect=dialect)
        return schema, stdin_sql

    if not input_arg:
        raise DdlParseError("Specify a .sql / .db input file, '-' for stdin, or --demo.")

    schema = load_schema(input_arg, dialect=dialect)
    p = Path(input_arg)
    try:
        with p.open("rb") as fh:
            hdr = fh.read(16)
        if hdr == b"SQLite format 3\x00" or p.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
            ddl_text = reconstruct_ddl_from_schema(schema)
        else:
            ddl_text = p.read_text(encoding="utf-8")
    except OSError:
        ddl_text = reconstruct_ddl_from_schema(schema)
    return schema, ddl_text


def _write_or_print(content: str, output_path: str | None) -> None:
    if output_path:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(content + ("\n" if not content.endswith("\n") else ""), encoding="utf-8")
    else:
        print(content)


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the `ddlcanvas` command-line tool."""
    raw_args = list(sys.argv[1:] if argv is None else argv)
    cfg = load_project_config()
    parser = _build_parser(cfg)

    if not raw_args:
        parser.print_help()
        return 0

    # Shorthand: `ddlcanvas schema.sql -o erd.svg` or `ddlcanvas --demo` routes to `render`
    first = raw_args[0]
    if first not in _SUBCOMMANDS and first not in ("-h", "--help", "-V", "--version"):
        raw_args = ["render", *raw_args]

    args = parser.parse_args(raw_args)

    try:
        if args.subcommand == "render":
            schema, _ = _load_cli_input(args.input, demo=bool(args.demo), dialect=str(args.dialect))
            fmt = str(args.format)
            if fmt == "mermaid":
                rendered = render_mermaid(schema)
            elif fmt == "dbml":
                rendered = render_dbml(schema)
            elif fmt == "json":
                rendered = json.dumps(schema_to_dict(schema), indent=2, ensure_ascii=False)
            else:
                rendered = render_erd_svg(
                    schema,
                    theme=str(args.theme),
                    animate=not bool(args.no_animate),
                    title=args.title,
                )
            _write_or_print(rendered, args.output)
            return 0

        if args.subcommand == "audit":
            schema, _ = _load_cli_input(args.input, demo=bool(args.demo), dialect=str(args.dialect))
            extra_ignores = [tok.strip() for tok in str(args.ignore).split(",") if tok.strip()]
            ignore_rules = (*cfg.ignore_rules, *extra_ignores)
            report = audit_schema(schema, ignore_rules=ignore_rules)

            fmt = str(args.format)
            if fmt == "json":
                print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
            elif fmt == "sql":
                if report.fix_sql:
                    print(report.fix_sql)
            else:
                print(report.format_text())

            return 1 if report.should_fail(str(args.fail_on)) else 0

        if args.subcommand == "seed":
            schema, _ = _load_cli_input(args.input, demo=bool(args.demo), dialect=str(args.dialect))
            rows = max(1, int(args.rows))
            seed_val = int(args.seed)
            if str(args.format) == "jsonl":
                seed_out = generate_seed_jsonl(schema, rows_per_table=rows, seed=seed_val)
            else:
                seed_out = generate_seed_sql(schema, rows_per_table=rows, seed=seed_val)
            _write_or_print(seed_out, args.output)
            return 0

        if args.subcommand == "studio":
            use_demo = bool(args.demo) or not args.input
            schema, ddl_text = _load_cli_input(args.input, demo=use_demo, dialect=str(args.dialect))
            if args.export_html:
                target = export_studio_html(
                    args.export_html,
                    schema,
                    ddl_text,
                    theme=str(args.theme),
                )
                print(f"Exported interactive Schema Canvas HTML to {target.name}")
                return 0
            run_studio_server(
                schema=schema,
                ddl_text=ddl_text,
                host=str(args.host),
                port=int(args.port),
                theme=str(args.theme),
                dialect=str(args.dialect),
                open_browser=not bool(args.no_browser),
            )
            return 0

        if args.subcommand == "mcp":
            serve_mcp_stdio(
                preload_path=args.input,
                demo=bool(args.demo),
                dialect=str(args.dialect),
            )
            return 0

        parser.print_help()
        return 0
    except DdlParseError as exc:
        print(f"ddlcanvas error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
