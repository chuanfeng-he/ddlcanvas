"""Tests for Browser ER Studio HTTP server, static HTML export, stdio MCP server, and CLI."""

from __future__ import annotations

import io
import json
import threading
from pathlib import Path
from urllib.request import Request, urlopen

import pytest

from ddlcanvas.cli import main
from ddlcanvas.ddl_parser import DEMO_SCHEMA_DDL, load_demo_schema
from ddlcanvas.mcp_server import serve_mcp_stdio
from ddlcanvas.studio_server import create_studio_http_server


def test_studio_http_server_live_endpoints() -> None:
    schema = load_demo_schema()
    server = create_studio_http_server(
        host="127.0.0.1",
        port=0,
        initial_schema=schema,
        initial_ddl=DEMO_SCHEMA_DDL,
        theme="midnight",
    )
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base_url = f"http://127.0.0.1:{port}"
        with urlopen(f"{base_url}/", timeout=5) as resp:
            html_body = resp.read().decode("utf-8")
            assert resp.status == 200
            assert "ddlcanvas Studio" in html_body
            assert "organizations" in html_body

        payload = json.dumps(
            {
                "ddl": "CREATE TABLE widgets (id UUID PRIMARY KEY, created_at TIMESTAMPTZ NOT NULL);",
                "theme": "emerald",
                "seed_rows": 3,
            }
        ).encode("utf-8")
        req = Request(
            f"{base_url}/api/analyze",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req, timeout=5) as resp:
            analyzed = json.loads(resp.read().decode("utf-8"))
            assert analyzed["theme"] == "emerald"
            assert analyzed["schema"]["table_count"] == 1
            assert analyzed["audit"]["score"] == 100
            assert "<svg" in analyzed["svg"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_mcp_stdio_ndjson_framing() -> None:
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "schema_inspect_erd",
                "arguments": {"format": "mermaid"},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "schema_audit_health",
                "arguments": {},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "schema_generate_seed",
                "arguments": {"rows": 2, "format": "jsonl"},
            },
        },
    ]
    raw_in = "\n".join(json.dumps(r) for r in requests).encode("utf-8") + b"\n"
    instream = io.BytesIO(raw_in)
    outstream = io.BytesIO()

    serve_mcp_stdio(demo=True, instream=instream, outstream=outstream)

    lines = [json.loads(line) for line in outstream.getvalue().decode("utf-8").splitlines() if line.strip()]
    assert len(lines) == 5
    assert lines[0]["result"]["serverInfo"]["name"] == "ddlcanvas"

    tool_names = [t["name"] for t in lines[1]["result"]["tools"]]
    assert tool_names == ["schema_inspect_erd", "schema_audit_health", "schema_generate_seed"]

    erd_data = json.loads(lines[2]["result"]["content"][0]["text"])
    assert erd_data["table_count"] == 7
    assert "erDiagram" in erd_data["diagram"]

    audit_data = json.loads(lines[3]["result"]["content"][0]["text"])
    assert audit_data["score"] == 80
    assert any(f["rule_id"] == "DDL001" for f in audit_data["findings"])

    seed_data = json.loads(lines[4]["result"]["content"][0]["text"])
    assert seed_data["rows_per_table"] == 2
    assert len(seed_data["output"].splitlines()) == 14


def test_mcp_stdio_content_length_framing() -> None:
    msg = {
        "jsonrpc": "2.0",
        "id": 10,
        "method": "tools/call",
        "params": {
            "name": "schema_audit_health",
            "arguments": {
                "ddl": "CREATE TABLE items (id UUID PRIMARY KEY, created_at TIMESTAMPTZ NOT NULL);",
            },
        },
    }
    body = json.dumps(msg).encode("utf-8")
    framed = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body
    instream = io.BytesIO(framed)
    outstream = io.BytesIO()

    serve_mcp_stdio(instream=instream, outstream=outstream)

    raw_out = outstream.getvalue()
    assert raw_out.startswith(b"Content-Length:")
    _, _, json_part = raw_out.partition(b"\r\n\r\n")
    parsed = json.loads(json_part.decode("utf-8"))
    report = json.loads(parsed["result"]["content"][0]["text"])
    assert report["score"] == 100
    assert report["grade"] == "A+"


def test_cli_render_audit_seed_and_studio_export(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    svg_out = tmp_path / "erd.svg"
    assert main(["render", "--demo", "-o", str(svg_out), "--theme", "blueprint"]) == 0
    assert svg_out.is_file()
    assert "<svg" in svg_out.read_text(encoding="utf-8")

    # Shorthand invocation without 'render' subcommand word
    mmd_out = tmp_path / "erd.mmd"
    assert main(["--demo", "--format", "mermaid", "-o", str(mmd_out)]) == 0
    assert mmd_out.read_text(encoding="utf-8").startswith("erDiagram")

    # Audit exit codes with --fail-on
    assert main(["audit", "--demo", "--fail-on", "critical"]) == 0
    _ = capsys.readouterr()
    assert main(["audit", "--demo", "--fail-on", "high", "--format", "sql"]) == 1
    sql_fix_stdout = capsys.readouterr().out
    assert "CREATE INDEX idx_runs_user_id ON runs (user_id);" in sql_fix_stdout

    # Seed CLI
    seed_out = tmp_path / "seed.sql"
    assert main(["seed", "--demo", "--rows", "2", "-o", str(seed_out)]) == 0
    assert "INSERT INTO organizations" in seed_out.read_text(encoding="utf-8")

    # Studio static HTML export
    html_out = tmp_path / "canvas.html"
    assert main(["studio", "--demo", "--export-html", str(html_out)]) == 0
    assert html_out.is_file()
    assert "ddlcanvas Studio" in html_out.read_text(encoding="utf-8")
