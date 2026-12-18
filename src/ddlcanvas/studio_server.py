"""Interactive Browser Drag-Zoom-Pan ER Canvas & Live SQL DDL Workbench (localhost & --export-html)."""

from __future__ import annotations

import json
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from ddlcanvas.ddl_parser import (
    DEMO_SCHEMA_DDL,
    DdlParseError,
    SchemaGraph,
    parse_ddl,
    schema_to_dict,
)
from ddlcanvas.layout_svg import THEMES, compute_layout, render_dbml, render_erd_svg, render_mermaid
from ddlcanvas.schema_doctor import audit_schema
from ddlcanvas.seed_synth import generate_seed_jsonl, generate_seed_sql

_MAX_REQUEST_BYTES = 2 * 1024 * 1024  # 2 MiB guard


def reconstruct_ddl_from_schema(schema: SchemaGraph) -> str:
    """Reconstruct readable CREATE TABLE / CREATE INDEX DDL when source was a binary SQLite .db file."""
    blocks: list[str] = [f"-- Introspected from {schema.source_name} ({schema.dialect})"]
    index_lines: list[str] = []

    for tbl in schema.tables:
        body_items: list[str] = []
        composite_pk = len(tbl.primary_key) > 1
        for col in tbl.columns:
            parts = [f"    {col.name} {col.raw_type}"]
            if col.primary_key and not composite_pk:
                parts.append("PRIMARY KEY")
            if not col.nullable and not (col.primary_key and not composite_pk):
                parts.append("NOT NULL")
            if col.unique and not col.primary_key:
                parts.append("UNIQUE")
            if col.default is not None:
                parts.append(f"DEFAULT {col.default}")
            body_items.append(" ".join(parts))

        if composite_pk:
            body_items.append(f"    PRIMARY KEY ({', '.join(tbl.primary_key)})")

        for fk in tbl.foreign_keys:
            clause = (
                f"    FOREIGN KEY ({', '.join(fk.columns)}) "
                f"REFERENCES {fk.ref_table}({', '.join(fk.ref_columns)})"
            )
            if fk.on_delete != "NO ACTION":
                clause += f" ON DELETE {fk.on_delete}"
            body_items.append(clause)

        blocks.append(f"CREATE TABLE {tbl.display_name} (\n" + ",\n".join(body_items) + "\n);")

        for idx in tbl.indexes:
            if not idx.implicit:
                uq = "UNIQUE " if idx.unique else ""
                index_lines.append(
                    f"CREATE {uq}INDEX {idx.name} ON {tbl.display_name} ({', '.join(idx.columns)});"
                )

    if index_lines:
        blocks.append("\n".join(index_lines))
    return "\n\n".join(blocks) + "\n"


def build_studio_bundle(
    schema: SchemaGraph,
    ddl_text: str,
    *,
    theme: str = "midnight",
    seed_rows: int = 5,
    seed: int = 42,
) -> dict[str, Any]:
    """Build the complete JSON state payload consumed by the Browser Schema Canvas."""
    resolved_theme = theme.lower() if theme.lower() in THEMES else "midnight"
    layout = compute_layout(schema)
    svg_text = render_erd_svg(schema, theme=resolved_theme, animate=True)
    doctor_report = audit_schema(schema)
    rows_clamped = max(1, min(50, int(seed_rows)))

    return {
        "ddl": ddl_text,
        "demo_ddl": DEMO_SCHEMA_DDL,
        "theme": resolved_theme,
        "seed_rows": rows_clamped,
        "seed": seed,
        "schema": schema_to_dict(schema),
        "svg": svg_text,
        "layout": layout.to_metadata_dict(),
        "audit": doctor_report.to_dict(),
        "mermaid": render_mermaid(schema),
        "dbml": render_dbml(schema),
        "seed_sql": generate_seed_sql(schema, rows_per_table=rows_clamped, seed=seed),
        "seed_jsonl": generate_seed_jsonl(schema, rows_per_table=rows_clamped, seed=seed),
    }


def _safe_json_for_html(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False)
    return raw.replace("</", "<\\/").replace("<!--", "<\\!--")


def render_studio_html(
    schema: SchemaGraph,
    ddl_text: str,
    *,
    theme: str = "midnight",
    standalone: bool = False,
) -> str:
    """Render the self-contained dark-mode Interactive ER Canvas & Live DDL Studio HTML."""
    bundle = build_studio_bundle(schema, ddl_text, theme=theme)
    bundle["standalone"] = standalone
    embedded_json = _safe_json_for_html(bundle)
    return _STUDIO_HTML_TEMPLATE.replace("__DDLCANVAS_INITIAL_STATE__", embedded_json)


def export_studio_html(
    output_path: str | Path,
    schema: SchemaGraph,
    ddl_text: str,
    *,
    theme: str = "midnight",
) -> Path:
    """Write a standalone, zero-server interactive HTML ER Canvas file."""
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    html_doc = render_studio_html(schema, ddl_text, theme=theme, standalone=True)
    target.write_text(html_doc, encoding="utf-8")
    return target


def create_studio_http_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    initial_schema: SchemaGraph,
    initial_ddl: str,
    theme: str = "midnight",
    dialect: str = "auto",
) -> ThreadingHTTPServer:
    """Create a ThreadingHTTPServer serving the interactive Browser ER Canvas."""
    state: dict[str, Any] = {
        "schema": initial_schema,
        "ddl": initial_ddl,
        "theme": theme if theme in THEMES else "midnight",
        "dialect": dialect,
    }

    class StudioHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            # Keep terminal quiet during interactive Studio typing
            return

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(encoded)

        def do_GET(self) -> None:
            path_only = self.path.split("?", 1)[0]
            if path_only in ("/", "/index.html"):
                html_doc = render_studio_html(
                    state["schema"],
                    state["ddl"],
                    theme=state["theme"],
                    standalone=False,
                )
                body = html_doc.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return

            if path_only == "/api/state":
                bundle = build_studio_bundle(
                    state["schema"],
                    state["ddl"],
                    theme=state["theme"],
                )
                self._send_json(HTTPStatus.OK, bundle)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found"})

        def do_POST(self) -> None:
            path_only = self.path.split("?", 1)[0]
            if path_only != "/api/analyze":
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found"})
                return

            try:
                content_len = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid Content-Length"})
                return

            if content_len <= 0 or content_len > _MAX_REQUEST_BYTES:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": f"Request body must be between 1 and {_MAX_REQUEST_BYTES} bytes."},
                )
                return

            raw_body = self.rfile.read(content_len)
            try:
                req = json.loads(raw_body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Malformed JSON request body."})
                return

            if not isinstance(req, dict):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Expected JSON object payload."})
                return

            ddl_input = str(req.get("ddl", state["ddl"]))
            req_theme = str(req.get("theme", state["theme"])).lower()
            if req_theme not in THEMES:
                req_theme = "midnight"
            req_dialect = str(req.get("dialect", state["dialect"])).lower()
            try:
                seed_rows = int(req.get("seed_rows", 5))
                seed_val = int(req.get("seed", 42))
            except (TypeError, ValueError):
                seed_rows = 5
                seed_val = 42

            try:
                parsed = parse_ddl(
                    ddl_input,
                    dialect=req_dialect,
                    source_name=state["schema"].source_name,
                )
            except DdlParseError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return

            state["schema"] = parsed
            state["ddl"] = ddl_input
            state["theme"] = req_theme
            bundle = build_studio_bundle(
                parsed,
                ddl_input,
                theme=req_theme,
                seed_rows=seed_rows,
                seed=seed_val,
            )
            self._send_json(HTTPStatus.OK, bundle)

    return ThreadingHTTPServer((host, port), StudioHandler)


def run_studio_server(
    *,
    schema: SchemaGraph,
    ddl_text: str,
    host: str = "127.0.0.1",
    port: int = 8765,
    theme: str = "midnight",
    dialect: str = "auto",
    open_browser: bool = True,
) -> None:
    """Start the local Browser ER Studio server until interrupted."""
    server = create_studio_http_server(
        host=host,
        port=port,
        initial_schema=schema,
        initial_ddl=ddl_text,
        theme=theme,
        dialect=dialect,
    )
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}"
    print(f"ddlcanvas Studio running at {url} (Ctrl+C to stop)")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


_STUDIO_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>ddlcanvas Studio — Interactive ER Canvas &amp; Schema Doctor</title>
  <style>
    :root {
      --bg: #070b14;
      --panel: #0d1424;
      --panel-alt: #111b30;
      --border: #1e2d4a;
      --text: #f1f5f9;
      --muted: #94a3b8;
      --accent: #38bdf8;
      --accent-2: #818cf8;
      --good: #10b981;
      --warn: #f59e0b;
      --bad: #ef4444;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      height: 100vh;
      display: flex;
      flex-direction: column;
      background: var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, Roboto, sans-serif;
      overflow: hidden;
    }
    header {
      height: 54px;
      padding: 0 18px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      background: var(--panel);
      border-bottom: 1px solid var(--border);
      flex-shrink: 0;
    }
    .brand {
      display: flex;
      align-items: center;
      gap: 10px;
      font-weight: 700;
      font-size: 15px;
      letter-spacing: 0.2px;
    }
    .brand-dot {
      width: 10px;
      height: 22px;
      border-radius: 3px;
      background: linear-gradient(180deg, var(--accent), var(--accent-2));
    }
    .stats-bar {
      display: flex;
      align-items: center;
      gap: 10px;
      font-size: 12px;
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    }
    .pill {
      padding: 4px 10px;
      border-radius: 999px;
      background: var(--panel-alt);
      border: 1px solid var(--border);
      color: var(--muted);
    }
    .pill strong { color: var(--text); }
    .score-pill { font-weight: 700; }
    .workspace {
      flex: 1;
      display: grid;
      grid-template-columns: 390px 1fr;
      min-height: 0;
    }
    .editor-pane {
      display: flex;
      flex-direction: column;
      background: var(--panel);
      border-right: 1px solid var(--border);
      min-height: 0;
    }
    .pane-toolbar {
      padding: 10px 12px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      border-bottom: 1px solid var(--border);
      flex-wrap: wrap;
    }
    .pane-title {
      font-size: 11.5px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.8px;
      color: var(--muted);
    }
    select, button, input {
      background: var(--panel-alt);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 5px 10px;
      font-size: 12px;
      cursor: pointer;
    }
    button:hover, select:hover {
      border-color: var(--accent);
    }
    button.primary {
      background: linear-gradient(135deg, #0284c7, #4f46e5);
      border-color: #38bdf8;
      font-weight: 600;
    }
    #ddl-editor {
      flex: 1;
      width: 100%;
      resize: none;
      border: 0;
      outline: none;
      padding: 14px;
      background: #080d19;
      color: #e2e8f0;
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      font-size: 12.5px;
      line-height: 1.55;
    }
    .status-line {
      padding: 7px 12px;
      font-size: 11.5px;
      color: var(--muted);
      border-top: 1px solid var(--border);
      display: flex;
      justify-content: space-between;
    }
    .right-pane {
      display: flex;
      flex-direction: column;
      min-width: 0;
      min-height: 0;
    }
    .tabs-bar {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 8px 14px;
      background: var(--panel);
      border-bottom: 1px solid var(--border);
    }
    .tabs { display: flex; gap: 6px; }
    .tab-btn {
      padding: 6px 13px;
      border-radius: 6px;
      font-weight: 600;
      color: var(--muted);
      background: transparent;
      border: 1px solid transparent;
    }
    .tab-btn.active {
      color: var(--text);
      background: var(--panel-alt);
      border-color: var(--accent);
    }
    .tab-view {
      display: none;
      flex: 1;
      min-height: 0;
      position: relative;
      overflow: hidden;
    }
    .tab-view.active {
      display: flex;
      flex-direction: column;
    }
    #canvas-viewport {
      flex: 1;
      width: 100%;
      height: 100%;
      overflow: hidden;
      cursor: grab;
      position: relative;
      background: radial-gradient(circle at 30% 20%, #0f172a, #060912);
    }
    #canvas-viewport.panning { cursor: grabbing; }
    #canvas-stage {
      transform-origin: 0 0;
      will-change: transform;
      display: inline-block;
    }
    #canvas-stage .ddl-table { cursor: move; }
    .canvas-hud {
      position: absolute;
      bottom: 16px;
      right: 16px;
      display: flex;
      gap: 6px;
      background: rgba(13, 20, 36, 0.92);
      padding: 6px;
      border-radius: 8px;
      border: 1px solid var(--border);
    }
    .canvas-hint {
      position: absolute;
      bottom: 16px;
      left: 16px;
      font-size: 11.5px;
      color: var(--muted);
      background: rgba(13, 20, 36, 0.86);
      padding: 6px 10px;
      border-radius: 6px;
      border: 1px solid var(--border);
      pointer-events: none;
    }
    .scroll-panel {
      flex: 1;
      overflow-y: auto;
      padding: 18px 22px;
    }
    .doctor-header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      margin-bottom: 16px;
      padding: 14px 16px;
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 10px;
    }
    .finding-card {
      padding: 13px 16px;
      margin-bottom: 10px;
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 8px;
    }
    .sev-badge {
      display: inline-block;
      padding: 2px 8px;
      border-radius: 4px;
      font-size: 10.5px;
      font-weight: 700;
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      margin-right: 8px;
    }
    .sev-CRITICAL { background: #450a0a; color: #fca5a5; border: 1px solid #dc2626; }
    .sev-HIGH { background: #451a03; color: #fdba74; border: 1px solid #ea580c; }
    .sev-MEDIUM { background: #422006; color: #fde047; border: 1px solid #ca8a04; }
    .sev-LOW { background: #082f49; color: #7dd3fc; border: 1px solid #0284c7; }
    pre.code-box {
      margin: 10px 0 0;
      padding: 12px 14px;
      background: #070b14;
      border: 1px solid var(--border);
      border-radius: 8px;
      color: #bae6fd;
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 12px;
      line-height: 1.5;
      overflow-x: auto;
      white-space: pre;
    }
  </style>
</head>
<body>
  <header>
    <div class="brand">
      <span class="brand-dot"></span>
      <span>ddlcanvas Studio</span>
      <span class="pill" id="source-pill">demo_saas.sql</span>
    </div>
    <div class="stats-bar">
      <span class="pill">Dialect: <strong id="stat-dialect">POSTGRES</strong></span>
      <span class="pill">Tables: <strong id="stat-tables">0</strong></span>
      <span class="pill">Relations: <strong id="stat-rels">0</strong></span>
      <span class="pill score-pill" id="stat-score">Score: 100/100 (A+)</span>
    </div>
  </header>

  <div class="workspace">
    <section class="editor-pane">
      <div class="pane-toolbar">
        <span class="pane-title">Live SQL DDL</span>
        <div style="display:flex; gap:6px; align-items:center;">
          <select id="theme-select" title="SVG Theme">
            <option value="midnight">Midnight</option>
            <option value="emerald">Emerald</option>
            <option value="blueprint">Blueprint</option>
          </select>
          <button id="btn-reset-demo" title="Load 7-table SaaS Demo DDL">Demo</button>
          <button id="btn-analyze" class="primary">Render</button>
        </div>
      </div>
      <textarea id="ddl-editor" spellcheck="false" aria-label="SQL DDL Editor"></textarea>
      <div class="status-line">
        <span id="editor-status">Ready</span>
        <span>Zero-Dep ER Engine</span>
      </div>
    </section>

    <section class="right-pane">
      <div class="tabs-bar">
        <div class="tabs">
          <button class="tab-btn active" data-tab="tab-canvas">ER Canvas</button>
          <button class="tab-btn" data-tab="tab-doctor" id="tab-btn-doctor">Schema Doctor</button>
          <button class="tab-btn" data-tab="tab-seed">Seed Synth</button>
          <button class="tab-btn" data-tab="tab-export">Mermaid &amp; DBML</button>
        </div>
        <div style="display:flex; gap:6px;">
          <button id="btn-download-svg">Download .svg</button>
        </div>
      </div>

      <div class="tab-view active" id="tab-canvas">
        <div id="canvas-viewport">
          <div id="canvas-stage"></div>
          <div class="canvas-hint">Drag background to pan · Scroll to zoom · Drag table cards to rearrange · Hover table to trace FK lineage</div>
          <div class="canvas-hud">
            <button id="btn-zoom-out">−</button>
            <button id="btn-zoom-fit">Fit</button>
            <button id="btn-zoom-in">+</button>
          </div>
        </div>
      </div>

      <div class="tab-view" id="tab-doctor">
        <div class="scroll-panel">
          <div class="doctor-header">
            <div>
              <div style="font-size:16px; font-weight:700;" id="doctor-headline">Health Score</div>
              <div style="font-size:12.5px; color:var(--muted); margin-top:4px;" id="doctor-subline">8 Architecture &amp; Performance Rules (DDL001–DDL008)</div>
            </div>
            <div style="display:flex; gap:8px;">
              <button id="btn-apply-fixes" class="primary">Apply SQL Fixes to DDL</button>
            </div>
          </div>
          <div id="doctor-findings-list"></div>
        </div>
      </div>

      <div class="tab-view" id="tab-seed">
        <div class="scroll-panel">
          <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:10px;">
            <div style="display:flex; gap:8px; align-items:center;">
              <span class="pane-title">Topological Synthetic Seed Data</span>
              <select id="seed-format-select">
                <option value="sql">SQL INSERTs</option>
                <option value="jsonl">JSONL Records</option>
              </select>
              <select id="seed-rows-select">
                <option value="3">3 rows / table</option>
                <option value="5" selected>5 rows / table</option>
                <option value="10">10 rows / table</option>
              </select>
            </div>
            <button id="btn-copy-seed">Copy Seed Output</button>
          </div>
          <pre class="code-box" id="seed-output-box"></pre>
        </div>
      </div>

      <div class="tab-view" id="tab-export">
        <div class="scroll-panel">
          <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:10px;">
            <div style="display:flex; gap:8px; align-items:center;">
              <span class="pane-title">Diagram Code Export</span>
              <select id="export-format-select">
                <option value="mermaid">Mermaid erDiagram</option>
                <option value="dbml">DBML</option>
              </select>
            </div>
            <button id="btn-copy-export">Copy Code</button>
          </div>
          <pre class="code-box" id="export-output-box"></pre>
        </div>
      </div>
    </section>
  </div>

  <script>
    const STATE = __DDLCANVAS_INITIAL_STATE__;
    let currentBundle = STATE;
    let panX = 24, panY = 18, scale = 1.0;
    let isPanning = false, panStartX = 0, panStartY = 0;
    let draggedNode = null;
    let nodeOffsets = {};
    let debounceTimer = null;

    const editorEl = document.getElementById("ddl-editor");
    const themeEl = document.getElementById("theme-select");
    const stageEl = document.getElementById("canvas-stage");
    const viewportEl = document.getElementById("canvas-viewport");
    const statusEl = document.getElementById("editor-status");

    function applyTransform() {
      stageEl.style.transform = `translate(${panX}px, ${panY}px) scale(${scale})`;
    }

    function fitCanvas() {
      const layout = currentBundle.layout || { width: 960, height: 640 };
      const vw = viewportEl.clientWidth || 900;
      const vh = viewportEl.clientHeight || 620;
      const sx = (vw - 40) / Math.max(200, layout.width);
      const sy = (vh - 40) / Math.max(200, layout.height);
      scale = Math.max(0.25, Math.min(1.15, Math.min(sx, sy)));
      panX = Math.max(12, (vw - layout.width * scale) / 2);
      panY = Math.max(12, (vh - layout.height * scale) / 2);
      applyTransform();
    }

    function computeBezierD(x1, y1, s1, x2, y2, s2, loopIdx) {
      if (s1 === s2) {
        const outset = 58 + (loopIdx || 0) * 18;
        const cx = Math.max(x1, x2) + outset * s1;
        return `M ${x1.toFixed(1)} ${y1.toFixed(1)} C ${cx.toFixed(1)} ${y1.toFixed(1)}, ${cx.toFixed(1)} ${y2.toFixed(1)}, ${x2.toFixed(1)} ${y2.toFixed(1)}`;
      }
      const dx = Math.abs(x2 - x1);
      const ctrl = Math.max(46, Math.min(140, dx * 0.48));
      return `M ${x1.toFixed(1)} ${y1.toFixed(1)} C ${(x1 + s1 * ctrl).toFixed(1)} ${y1.toFixed(1)}, ${(x2 + s2 * ctrl).toFixed(1)} ${y2.toFixed(1)}, ${x2.toFixed(1)} ${y2.toFixed(1)}`;
    }

    function updateDynamicEdges() {
      const meta = currentBundle.layout;
      if (!meta || !meta.tables) return;
      const edgeGroups = stageEl.querySelectorAll(".ddl-edge");
      let sameColIdx = 0;
      edgeGroups.forEach((g) => {
        const idx = Number(g.getAttribute("data-edge-index"));
        const eMeta = meta.edges[idx];
        if (!eMeta) return;
        const pKey = eMeta.parent_table.toLowerCase();
        const cKey = eMeta.child_table.toLowerCase();
        const pTbl = meta.tables[pKey];
        const cTbl = meta.tables[cKey];
        if (!pTbl || !cTbl) return;

        const pOff = nodeOffsets[pKey] || { dx: 0, dy: 0 };
        const cOff = nodeOffsets[cKey] || { dx: 0, dy: 0 };
        const px = pTbl.x + pOff.dx;
        const py = pTbl.y + pOff.dy;
        const cx = cTbl.x + cOff.dx;
        const cy = cTbl.y + cOff.dy;

        const y1 = py + (pTbl.col_offsets[eMeta.parent_col.toLowerCase()] || meta.header_height / 2);
        const y2 = cy + (cTbl.col_offsets[eMeta.child_col.toLowerCase()] || meta.header_height / 2);

        let x1, x2, s1, s2, loopI = 0;
        if (px + pTbl.width + 20 < cx) {
          x1 = px + pTbl.width; s1 = 1;
          x2 = cx; s2 = -1;
        } else if (cx + cTbl.width + 20 < px) {
          x1 = px; s1 = -1;
          x2 = cx + cTbl.width; s2 = 1;
        } else {
          x1 = px + pTbl.width; s1 = 1;
          x2 = cx + cTbl.width; s2 = 1;
          loopI = sameColIdx++;
        }

        const d = computeBezierD(x1, y1, s1, x2, y2, s2, loopI);
        g.querySelectorAll("path.ddl-edge-base, path.ddl-edge-pulse").forEach((p) => p.setAttribute("d", d));

        const pa = g.querySelector(".ddl-glyph-parent-a");
        const pb = g.querySelector(".ddl-glyph-parent-b");
        if (pa && pb) {
          pa.setAttribute("x1", x1 + s1 * 5); pa.setAttribute("x2", x1 + s1 * 5);
          pa.setAttribute("y1", y1 - 5); pa.setAttribute("y2", y1 + 5);
          pb.setAttribute("x1", x1 + s1 * 9); pb.setAttribute("x2", x1 + s1 * 9);
          pb.setAttribute("y1", y1 - 5); pb.setAttribute("y2", y1 + 5);
        }
        const crow = g.querySelector(".ddl-glyph-crow");
        if (crow) {
          const nx = x2 + s2 * 11;
          crow.setAttribute("d", `M ${nx} ${y2} L ${x2} ${y2 - 5.5} M ${nx} ${y2} L ${x2} ${y2} M ${nx} ${y2} L ${x2} ${y2 + 5.5}`);
        }
        const cbar = g.querySelector(".ddl-glyph-child-bar");
        if (cbar) {
          cbar.setAttribute("x1", x2 + s2 * 6); cbar.setAttribute("x2", x2 + s2 * 6);
          cbar.setAttribute("y1", y2 - 5); cbar.setAttribute("y2", y2 + 5);
        }
        const opt = g.querySelector(".ddl-glyph-opt");
        if (opt) {
          opt.setAttribute("cx", x2 + s2 * 15.5); opt.setAttribute("cy", y2);
        }
        const req = g.querySelector(".ddl-glyph-req");
        if (req) {
          req.setAttribute("x1", x2 + s2 * 15.5); req.setAttribute("x2", x2 + s2 * 15.5);
          req.setAttribute("y1", y2 - 5); req.setAttribute("y2", y2 + 5);
        }
      });
    }

    function bindSvgInteractions() {
      nodeOffsets = {};
      const tableNodes = stageEl.querySelectorAll(".ddl-table");
      const edgeNodes = stageEl.querySelectorAll(".ddl-edge");

      tableNodes.forEach((node) => {
        const tName = node.getAttribute("data-table") || "";
        const tKey = tName.toLowerCase();

        node.addEventListener("mouseenter", () => {
          if (draggedNode) return;
          const connected = new Set([tKey]);
          edgeNodes.forEach((e) => {
            const p = (e.getAttribute("data-parent") || "").toLowerCase();
            const c = (e.getAttribute("data-child") || "").toLowerCase();
            if (p === tKey || c === tKey) {
              connected.add(p);
              connected.add(c);
              e.style.opacity = "1";
            } else {
              e.style.opacity = "0.16";
            }
          });
          tableNodes.forEach((other) => {
            const ok = (other.getAttribute("data-table") || "").toLowerCase();
            other.style.opacity = connected.has(ok) ? "1" : "0.24";
          });
        });

        node.addEventListener("mouseleave", () => {
          if (draggedNode) return;
          edgeNodes.forEach((e) => { e.style.opacity = "1"; });
          tableNodes.forEach((other) => { other.style.opacity = "1"; });
        });

        node.addEventListener("mousedown", (ev) => {
          ev.stopPropagation();
          const cur = nodeOffsets[tKey] || { dx: 0, dy: 0 };
          draggedNode = { el: node, key: tKey, startX: ev.clientX, startY: ev.clientY, origDx: cur.dx, origDy: cur.dy };
        });
      });
    }

    function renderBundle(bundle, shouldFit) {
      currentBundle = bundle;
      document.getElementById("source-pill").textContent = bundle.schema.source_name;
      document.getElementById("stat-dialect").textContent = bundle.schema.dialect.toUpperCase();
      document.getElementById("stat-tables").textContent = String(bundle.schema.table_count);
      document.getElementById("stat-rels").textContent = String(bundle.schema.relationship_count);

      const scoreEl = document.getElementById("stat-score");
      scoreEl.textContent = `Score: ${bundle.audit.score}/100 (${bundle.audit.grade})`;
      scoreEl.style.color = bundle.audit.score >= 90 ? "#34d399" : (bundle.audit.score >= 75 ? "#fbbf24" : "#f87171");

      document.getElementById("tab-btn-doctor").textContent = `Schema Doctor (${bundle.audit.findings.length})`;

      stageEl.innerHTML = bundle.svg;
      bindSvgInteractions();
      if (shouldFit) fitCanvas();

      // Doctor view
      document.getElementById("doctor-headline").textContent =
        `Schema Health Score: ${bundle.audit.score}/100 (Grade ${bundle.audit.grade})`;
      const listEl = document.getElementById("doctor-findings-list");
      listEl.innerHTML = "";
      const fixBtn = document.getElementById("btn-apply-fixes");
      fixBtn.style.display = bundle.audit.findings.length > 0 ? "inline-block" : "none";

      if (bundle.audit.findings.length === 0) {
        const okDiv = document.createElement("div");
        okDiv.className = "finding-card";
        okDiv.style.borderColor = "#059669";
        okDiv.textContent = "100% Clean — Zero findings across DDL001–DDL008.";
        listEl.appendChild(okDiv);
      } else {
        bundle.audit.findings.forEach((f) => {
          const card = document.createElement("div");
          card.className = "finding-card";
          const hdr = document.createElement("div");
          const badge = document.createElement("span");
          badge.className = `sev-badge sev-${f.severity}`;
          badge.textContent = `${f.severity} · ${f.rule_id}`;
          const titleSpan = document.createElement("strong");
          const target = f.column ? `${f.table}.${f.column}` : f.table;
          titleSpan.textContent = `${target} — ${f.title}`;
          hdr.appendChild(badge);
          hdr.appendChild(titleSpan);

          const msg = document.createElement("div");
          msg.style.cssText = "font-size:12.5px; color:var(--muted); margin-top:6px;";
          msg.textContent = f.message;
          card.appendChild(hdr);
          card.appendChild(msg);

          if (f.fix_sql) {
            const pre = document.createElement("pre");
            pre.className = "code-box";
            pre.textContent = f.fix_sql;
            card.appendChild(pre);
          }
          listEl.appendChild(card);
        });
      }

      refreshSeedBox();
      refreshExportBox();
    }

    function refreshSeedBox() {
      const fmt = document.getElementById("seed-format-select").value;
      document.getElementById("seed-output-box").textContent =
        fmt === "jsonl" ? currentBundle.seed_jsonl : currentBundle.seed_sql;
    }

    function refreshExportBox() {
      const fmt = document.getElementById("export-format-select").value;
      document.getElementById("export-output-box").textContent =
        fmt === "dbml" ? currentBundle.dbml : currentBundle.mermaid;
    }

    async function requestAnalyze(shouldFit) {
      if (STATE.standalone) {
        statusEl.textContent = "Standalone HTML snapshot (run `ddlcanvas studio` for live Python engine)";
        return;
      }
      statusEl.textContent = "Analyzing DDL...";
      try {
        const resp = await fetch("/api/analyze", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            ddl: editorEl.value,
            theme: themeEl.value,
            seed_rows: Number(document.getElementById("seed-rows-select").value || 5),
          }),
        });
        const data = await resp.json();
        if (!resp.ok) {
          statusEl.textContent = data.error || "DDL parse error";
          return;
        }
        statusEl.textContent = "Synced live";
        renderBundle(data, Boolean(shouldFit));
      } catch (err) {
        statusEl.textContent = "Offline from local Studio server";
      }
    }

    // Apply Doctor fixes directly into the DDL editor text
    document.getElementById("btn-apply-fixes").addEventListener("click", () => {
      let ddl = editorEl.value;
      const appendIndexes = [];
      (currentBundle.audit.findings || []).forEach((f) => {
        if (!f.fix_sql) return;
        if (f.fix_sql.startsWith("CREATE INDEX ")) {
          if (!ddl.includes(f.fix_sql)) appendIndexes.push(f.fix_sql);
        } else if (f.rule_id === "DDL004" && f.column) {
          const colRe = new RegExp(`(\\\\b${f.column}\\\\s+)(?:FLOAT8?|REAL|DOUBLE(?:\\\\s+PRECISION)?)\\\\b`, "i");
          ddl = ddl.replace(colRe, "$1NUMERIC(12, 4)");
        } else if (f.rule_id === "DDL008" && f.column && f.fix_sql.includes("TIMESTAMPTZ")) {
          const tsRe = new RegExp(`(\\\\b${f.column}\\\\s+)TIMESTAMP(?:\\\\s+WITHOUT\\\\s+TIME\\\\s+ZONE)?\\\\b`, "i");
          ddl = ddl.replace(tsRe, "$1TIMESTAMPTZ");
        } else if (f.rule_id === "DDL008" && f.column && f.fix_sql.includes("password_hash")) {
          const pwRe = new RegExp(`\\\\b${f.column}(\\\\s+(?:VARCHAR|TEXT|CHAR))`, "i");
          ddl = ddl.replace(pwRe, "password_hash$1");
        } else if (f.rule_id === "DDL006" && f.fix_sql.startsWith("DROP INDEX ")) {
          const idxName = f.fix_sql.replace("DROP INDEX ", "").replace(";", "").trim();
          const dropRe = new RegExp(`CREATE\\\\s+(?:UNIQUE\\\\s+)?INDEX[^;]*\\\\b${idxName}\\\\b[^;]*;\\\\s*`, "i");
          ddl = ddl.replace(dropRe, "");
        }
      });
      if (appendIndexes.length > 0) {
        ddl = ddl.trimEnd() + "\\n\\n-- Auto-remediated FK indexes (Schema Doctor)\\n" + appendIndexes.join("\\n") + "\\n";
      }
      editorEl.value = ddl;
      requestAnalyze(false);
    });

    // Pan & Zoom handlers
    viewportEl.addEventListener("mousedown", (ev) => {
      isPanning = true;
      panStartX = ev.clientX - panX;
      panStartY = ev.clientY - panY;
      viewportEl.classList.add("panning");
    });

    window.addEventListener("mousemove", (ev) => {
      if (draggedNode) {
        const dx = draggedNode.origDx + (ev.clientX - draggedNode.startX) / scale;
        const dy = draggedNode.origDy + (ev.clientY - draggedNode.startY) / scale;
        nodeOffsets[draggedNode.key] = { dx, dy };
        draggedNode.el.setAttribute("transform", `translate(${dx.toFixed(1)}, ${dy.toFixed(1)})`);
        updateDynamicEdges();
        return;
      }
      if (!isPanning) return;
      panX = ev.clientX - panStartX;
      panY = ev.clientY - panStartY;
      applyTransform();
    });

    window.addEventListener("mouseup", () => {
      isPanning = false;
      draggedNode = null;
      viewportEl.classList.remove("panning");
    });

    viewportEl.addEventListener("wheel", (ev) => {
      ev.preventDefault();
      const rect = viewportEl.getBoundingClientRect();
      const mx = ev.clientX - rect.left;
      const my = ev.clientY - rect.top;
      const factor = ev.deltaY < 0 ? 1.1 : 0.9;
      const nextScale = Math.max(0.2, Math.min(2.8, scale * factor));
      panX = mx - ((mx - panX) / scale) * nextScale;
      panY = my - ((my - panY) / scale) * nextScale;
      scale = nextScale;
      applyTransform();
    }, { passive: false });

    document.getElementById("btn-zoom-in").addEventListener("click", () => { scale = Math.min(2.8, scale * 1.15); applyTransform(); });
    document.getElementById("btn-zoom-out").addEventListener("click", () => { scale = Math.max(0.2, scale / 1.15); applyTransform(); });
    document.getElementById("btn-zoom-fit").addEventListener("click", fitCanvas);

    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
        document.querySelectorAll(".tab-view").forEach((v) => v.classList.remove("active"));
        btn.classList.add("active");
        const target = document.getElementById(btn.getAttribute("data-tab"));
        if (target) target.classList.add("active");
        if (btn.getAttribute("data-tab") === "tab-canvas") fitCanvas();
      });
    });

    editorEl.addEventListener("input", () => {
      if (debounceTimer) clearTimeout(debounceTimer);
      debounceTimer = setTimeout(() => requestAnalyze(false), 260);
    });
    themeEl.addEventListener("change", () => requestAnalyze(false));
    document.getElementById("seed-rows-select").addEventListener("change", () => requestAnalyze(false));
    document.getElementById("seed-format-select").addEventListener("change", refreshSeedBox);
    document.getElementById("export-format-select").addEventListener("change", refreshExportBox);
    document.getElementById("btn-analyze").addEventListener("click", () => requestAnalyze(true));
    document.getElementById("btn-reset-demo").addEventListener("click", () => {
      editorEl.value = STATE.demo_ddl;
      requestAnalyze(true);
    });

    document.getElementById("btn-download-svg").addEventListener("click", () => {
      const blob = new Blob([currentBundle.svg], { type: "image/svg+xml;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = (currentBundle.schema.source_name.replace(/\\.[^.]+$/, "") || "schema") + ".svg";
      a.click();
      URL.revokeObjectURL(url);
    });

    document.getElementById("btn-copy-seed").addEventListener("click", () => {
      navigator.clipboard.writeText(document.getElementById("seed-output-box").textContent || "");
    });
    document.getElementById("btn-copy-export").addEventListener("click", () => {
      navigator.clipboard.writeText(document.getElementById("export-output-box").textContent || "");
    });

    // Boot initial bundle
    editorEl.value = STATE.ddl;
    themeEl.value = STATE.theme || "midnight";
    renderBundle(STATE, true);
  </script>
</body>
</html>
"""
