"""Built-in stdio JSON-RPC 2.0 Model Context Protocol (MCP) server for AI coding agents."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, BinaryIO

from ddlcanvas.ddl_parser import (
    DdlParseError,
    SchemaGraph,
    load_demo_schema,
    load_schema,
    schema_to_dict,
)
from ddlcanvas.layout_svg import render_dbml, render_erd_svg, render_mermaid
from ddlcanvas.schema_doctor import audit_schema
from ddlcanvas.seed_synth import generate_seed_jsonl, generate_seed_sql, topological_sort_tables

MCP_PROTOCOL_VERSION = "2024-11-05"
SERVER_VERSION = "0.1.0"

_TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "schema_inspect_erd",
        "description": (
            "Parse a SQL DDL file/string (PostgreSQL, MySQL, SQLite) or live SQLite .db file and return "
            "structured table/FK metadata, topological parent-to-child layer ordering, and an ER diagram "
            "in Mermaid, DBML, animated dark-mode SVG, or JSON format."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Optional path to a .sql DDL file or .db / .sqlite database.",
                },
                "ddl": {
                    "type": "string",
                    "description": "Optional inline SQL DDL statements to inspect directly.",
                },
                "format": {
                    "type": "string",
                    "enum": ["mermaid", "dbml", "svg", "json"],
                    "default": "mermaid",
                    "description": "Diagram output format (mermaid, dbml, svg, or json).",
                },
                "theme": {
                    "type": "string",
                    "enum": ["midnight", "emerald", "blueprint"],
                    "default": "midnight",
                    "description": "Theme used when format is 'svg'.",
                },
                "dialect": {
                    "type": "string",
                    "enum": ["auto", "postgres", "mysql", "sqlite"],
                    "default": "auto",
                    "description": "SQL dialect override (auto, postgres, mysql, sqlite).",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "schema_audit_health",
        "description": (
            "Run Schema Doctor's 8 database architecture & performance rules (DDL001–DDL008) to detect "
            "unindexed foreign keys, missing primary keys, broken FK references, float currency columns, "
            "circular FK / cascade chains, redundant indexes, ID type mismatches, and naive timestamps, "
            "returning a 0–100 score and ready-to-run remediation SQL."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Optional path to a .sql DDL file or .db / .sqlite database.",
                },
                "ddl": {
                    "type": "string",
                    "description": "Optional inline SQL DDL statements to audit directly.",
                },
                "dialect": {
                    "type": "string",
                    "enum": ["auto", "postgres", "mysql", "sqlite"],
                    "default": "auto",
                    "description": "SQL dialect override (auto, postgres, mysql, sqlite).",
                },
                "ignore_rules": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional rule IDs to ignore (e.g. ['DDL008']).",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "schema_generate_seed",
        "description": (
            "Generate deterministic, Kahn-topologically sorted synthetic seed data (SQL INSERT statements "
            "or JSONL records) guaranteed to satisfy foreign-key referential integrity."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Optional path to a .sql DDL file or .db / .sqlite database.",
                },
                "ddl": {
                    "type": "string",
                    "description": "Optional inline SQL DDL statements.",
                },
                "rows": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 100,
                    "default": 5,
                    "description": "Number of synthetic rows to generate per table (1–100).",
                },
                "seed": {
                    "type": "integer",
                    "default": 42,
                    "description": "Deterministic PRNG integer seed.",
                },
                "format": {
                    "type": "string",
                    "enum": ["sql", "jsonl"],
                    "default": "sql",
                    "description": "Seed output format ('sql' or 'jsonl').",
                },
                "dialect": {
                    "type": "string",
                    "enum": ["auto", "postgres", "mysql", "sqlite"],
                    "default": "auto",
                    "description": "SQL dialect override.",
                },
            },
            "additionalProperties": False,
        },
    },
]


class McpSchemaServer:
    """Zero-dependency MCP server exposing DDL/SQLite ER inspection, Schema Doctor, and Seed Synth."""

    def __init__(
        self,
        preload_path: str | Path | None = None,
        *,
        demo: bool = False,
        dialect: str = "auto",
    ) -> None:
        self._default_dialect = dialect
        self._preloaded: SchemaGraph | None = None
        if demo:
            self._preloaded = load_demo_schema()
        elif preload_path is not None:
            self._preloaded = load_schema(preload_path, dialect=dialect)

    def _resolve_schema(self, arguments: dict[str, Any]) -> SchemaGraph:
        raw_ddl = arguments.get("ddl")
        raw_path = arguments.get("path")
        dialect = str(arguments.get("dialect", self._default_dialect))

        if isinstance(raw_ddl, str) and raw_ddl.strip():
            return load_schema(ddl_text=raw_ddl, dialect=dialect)
        if isinstance(raw_path, str) and raw_path.strip():
            return load_schema(raw_path.strip(), dialect=dialect)
        if self._preloaded is not None:
            return self._preloaded
        raise DdlParseError(
            "Provide 'ddl' (SQL string) or 'path' (.sql / .db file), or start `ddlcanvas mcp` with a preloaded file or --demo."
        )

    def handle_message(self, message: dict[str, Any]) -> dict[str, Any] | None:
        """Process a JSON-RPC 2.0 request or notification and return response dict (or None)."""
        method = message.get("method")
        has_id = "id" in message
        req_id = message.get("id")

        if not isinstance(method, str):
            if has_id:
                return _jsonrpc_error(req_id, -32600, "Invalid Request: missing 'method'")
            return None

        if method.startswith("notifications/"):
            return None

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {
                        "name": "ddlcanvas",
                        "version": SERVER_VERSION,
                    },
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": _TOOL_DEFINITIONS},
            }

        if method == "tools/call":
            params = message.get("params")
            if not isinstance(params, dict):
                return _jsonrpc_error(req_id, -32602, "Invalid params: expected object")
            tool_name = params.get("name")
            raw_args = params.get("arguments")
            arguments = raw_args if isinstance(raw_args, dict) else {}
            result_payload = self._dispatch_tool(str(tool_name), arguments)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": result_payload,
            }

        if has_id:
            return _jsonrpc_error(req_id, -32601, f"Method not found: {method}")
        return None

    def _dispatch_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if tool_name not in ("schema_inspect_erd", "schema_audit_health", "schema_generate_seed"):
            return _tool_result_payload(f"Unknown tool: {tool_name}", is_error=True)

        try:
            schema = self._resolve_schema(arguments)

            if tool_name == "schema_inspect_erd":
                fmt = str(arguments.get("format", "mermaid")).lower()
                theme = str(arguments.get("theme", "midnight")).lower()
                ordered_tables, has_cycle = topological_sort_tables(schema)
                if fmt == "svg":
                    diagram_str = render_erd_svg(schema, theme=theme)
                elif fmt == "dbml":
                    diagram_str = render_dbml(schema)
                elif fmt == "json":
                    diagram_str = json.dumps(schema_to_dict(schema), indent=2, ensure_ascii=False)
                else:
                    fmt = "mermaid"
                    diagram_str = render_mermaid(schema)

                out = {
                    **schema_to_dict(schema),
                    "topological_order": [t.display_name for t in ordered_tables],
                    "has_fk_cycle": has_cycle,
                    "diagram_format": fmt,
                    "diagram": diagram_str,
                }
                return _tool_result_payload(json.dumps(out, indent=2, ensure_ascii=False))

            if tool_name == "schema_audit_health":
                raw_ignore = arguments.get("ignore_rules", [])
                ignore_list = (
                    [str(x) for x in raw_ignore] if isinstance(raw_ignore, list) else []
                )
                report = audit_schema(schema, ignore_rules=ignore_list)
                return _tool_result_payload(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))

            # schema_generate_seed
            rows = _clamp_int(arguments.get("rows"), default=5, low=1, high=100)
            seed = _clamp_int(arguments.get("seed"), default=42, low=-2_000_000_000, high=2_000_000_000)
            fmt = str(arguments.get("format", "sql")).lower()
            ordered_tables, has_cycle = topological_sort_tables(schema)
            if fmt == "jsonl":
                seed_text = generate_seed_jsonl(schema, rows_per_table=rows, seed=seed)
            else:
                fmt = "sql"
                seed_text = generate_seed_sql(schema, rows_per_table=rows, seed=seed)

            seed_out = {
                "source_name": schema.source_name,
                "dialect": schema.dialect,
                "topological_order": [t.display_name for t in ordered_tables],
                "has_fk_cycle": has_cycle,
                "rows_per_table": rows,
                "seed": seed,
                "format": fmt,
                "output": seed_text,
            }
            return _tool_result_payload(json.dumps(seed_out, indent=2, ensure_ascii=False))
        except DdlParseError as exc:
            return _tool_result_payload(str(exc), is_error=True)


def _clamp_int(raw_val: Any, *, default: int, low: int, high: int) -> int:
    try:
        parsed = int(raw_val)
    except (TypeError, ValueError):
        return default
    return max(low, min(parsed, high))


def _tool_result_payload(text: str, *, is_error: bool = False) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "content": [{"type": "text", "text": text}],
    }
    if is_error:
        payload["isError"] = True
    return payload


def _jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": code, "message": message},
    }


def _write_rpc_response(writer: BinaryIO, payload: dict[str, Any], *, use_headers: bool) -> None:
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if use_headers:
        header = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii")
        writer.write(header + encoded)
    else:
        writer.write(encoded + b"\n")
    writer.flush()


def serve_mcp_stdio(
    preload_path: str | Path | None = None,
    *,
    demo: bool = False,
    dialect: str = "auto",
    instream: BinaryIO | None = None,
    outstream: BinaryIO | None = None,
) -> None:
    """Run the MCP JSON-RPC 2.0 server over stdio (supports both NDJSON and Content-Length framing)."""
    reader = instream if instream is not None else sys.stdin.buffer
    writer = outstream if outstream is not None else sys.stdout.buffer

    server = McpSchemaServer(preload_path=preload_path, demo=demo, dialect=dialect)

    while True:
        first_line = reader.readline()
        if not first_line:
            break
        stripped = first_line.strip()
        if not stripped:
            continue

        use_headers = False
        if stripped.lower().startswith(b"content-length:"):
            use_headers = True
            _, _, len_part = stripped.partition(b":")
            try:
                content_length = int(len_part.strip())
            except ValueError:
                continue
            while True:
                hdr = reader.readline()
                if not hdr or hdr in (b"\r\n", b"\n"):
                    break
            raw_payload = reader.read(content_length)
        else:
            raw_payload = stripped

        try:
            decoded = json.loads(raw_payload.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            err_resp = _jsonrpc_error(None, -32700, "Parse error: invalid JSON")
            _write_rpc_response(writer, err_resp, use_headers=use_headers)
            continue

        if not isinstance(decoded, dict):
            err_resp = _jsonrpc_error(None, -32600, "Invalid Request: expected JSON object")
            _write_rpc_response(writer, err_resp, use_headers=use_headers)
            continue

        response = server.handle_message(decoded)
        if response is not None:
            _write_rpc_response(writer, response, use_headers=use_headers)
