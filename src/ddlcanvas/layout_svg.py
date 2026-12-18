"""Sugiyama layered topological ER layout & pure-CSS animated dark-glass SVG, Mermaid, and DBML exporters."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from typing import Any

from ddlcanvas.ddl_parser import ColumnDef, ForeignKeyDef, SchemaGraph, TableDef


@dataclass(frozen=True)
class ThemePalette:
    """Color tokens for an SVG ER diagram theme."""

    name: str
    bg_start: str
    bg_end: str
    grid_dot: str
    banner_bg: str
    banner_border: str
    card_bg: str
    card_border: str
    header_start: str
    header_end: str
    accent_start: str
    accent_end: str
    row_alt: str
    text_primary: str
    text_secondary: str
    text_muted: str
    pk_bg: str
    pk_border: str
    pk_text: str
    fk_bg: str
    fk_border: str
    fk_text: str
    uq_text: str
    edge_base: str
    edge_pulse: str


THEMES: dict[str, ThemePalette] = {
    "midnight": ThemePalette(
        name="midnight",
        bg_start="#070b14",
        bg_end="#0f172a",
        grid_dot="#1e293b",
        banner_bg="#0b1324",
        banner_border="#1e293b",
        card_bg="#0f172a",
        card_border="#24324a",
        header_start="#172554",
        header_end="#0f172a",
        accent_start="#38bdf8",
        accent_end="#818cf8",
        row_alt="#131d33",
        text_primary="#f8fafc",
        text_secondary="#cbd5e1",
        text_muted="#64748b",
        pk_bg="#451a03",
        pk_border="#d97706",
        pk_text="#fbbf24",
        fk_bg="#082f49",
        fk_border="#0284c7",
        fk_text="#38bdf8",
        uq_text="#c084fc",
        edge_base="#3b82f6",
        edge_pulse="#38bdf8",
    ),
    "emerald": ThemePalette(
        name="emerald",
        bg_start="#04100c",
        bg_end="#081c15",
        grid_dot="#133327",
        banner_bg="#071913",
        banner_border="#143d2e",
        card_bg="#091d16",
        card_border="#184736",
        header_start="#064e3b",
        header_end="#091d16",
        accent_start="#10b981",
        accent_end="#34d399",
        row_alt="#0d261d",
        text_primary="#ecfdf5",
        text_secondary="#a7f3d0",
        text_muted="#528973",
        pk_bg="#451a03",
        pk_border="#d97706",
        pk_text="#fbbf24",
        fk_bg="#052e23",
        fk_border="#059669",
        fk_text="#34d399",
        uq_text="#5eead4",
        edge_base="#10b981",
        edge_pulse="#6ee7b7",
    ),
    "blueprint": ThemePalette(
        name="blueprint",
        bg_start="#051324",
        bg_end="#0b2545",
        grid_dot="#193b68",
        banner_bg="#081c36",
        banner_border="#1d4477",
        card_bg="#091f3c",
        card_border="#255491",
        header_start="#1e3a8a",
        header_end="#0a2242",
        accent_start="#60a5fa",
        accent_end="#93c5fd",
        row_alt="#0d284c",
        text_primary="#f0f9ff",
        text_secondary="#bae6fd",
        text_muted="#7aa2cc",
        pk_bg="#422006",
        pk_border="#eab308",
        pk_text="#fde047",
        fk_bg="#0c2d57",
        fk_border="#3b82f6",
        fk_text="#93c5fd",
        uq_text="#bfdbfe",
        edge_base="#60a5fa",
        edge_pulse="#e0f2fe",
    ),
}

_HEADER_HEIGHT = 40
_ROW_HEIGHT = 26
_CARD_PAD_BOTTOM = 10
_BANNER_HEIGHT = 68
_CANVAS_MARGIN_X = 40
_CANVAS_MARGIN_Y = 28
_LAYER_GAP_X = 118
_CARD_GAP_Y = 28


@dataclass
class TableBox:
    """Positioned ER table card inside the Sugiyama SVG layout."""

    table: TableDef
    layer: int
    x: float
    y: float
    width: float
    height: float
    col_y: dict[str, float]


@dataclass
class EdgeRoute:
    """Routed cubic-bezier foreign-key edge between parent PK and child FK."""

    fk: ForeignKeyDef
    parent_table: str
    parent_col: str
    child_table: str
    child_col: str
    x1: float
    y1: float
    parent_side: int  # +1 right edge, -1 left edge
    x2: float
    y2: float
    child_side: int  # -1 left edge, +1 right edge
    path_d: str
    is_one_to_one: bool
    is_optional: bool


@dataclass
class LayoutGraph:
    """Complete computed coordinates and edge routes for a SchemaGraph."""

    width: float
    height: float
    boxes: dict[str, TableBox]
    layers: list[list[str]]
    edges: list[EdgeRoute]

    def to_metadata_dict(self) -> dict[str, Any]:
        return {
            "width": self.width,
            "height": self.height,
            "header_height": _HEADER_HEIGHT,
            "row_height": _ROW_HEIGHT,
            "layers": self.layers,
            "tables": {
                key: {
                    "display_name": box.table.display_name,
                    "layer": box.layer,
                    "x": box.x,
                    "y": box.y,
                    "width": box.width,
                    "height": box.height,
                    "col_offsets": {c_low: round(cy - box.y, 2) for c_low, cy in box.col_y.items()},
                }
                for key, box in self.boxes.items()
            },
            "edges": [
                {
                    "parent_table": e.parent_table,
                    "parent_col": e.parent_col,
                    "child_table": e.child_table,
                    "child_col": e.child_col,
                    "is_one_to_one": e.is_one_to_one,
                    "is_optional": e.is_optional,
                    "on_delete": e.fk.on_delete,
                }
                for e in self.edges
            ],
        }


def _short_type_label(raw_type: str) -> str:
    t = raw_type.upper().strip()
    replacements = {
        "CHARACTER VARYING": "VARCHAR",
        "TIMESTAMP WITH TIME ZONE": "TIMESTAMPTZ",
        "TIMESTAMP WITHOUT TIME ZONE": "TIMESTAMP",
        "DOUBLE PRECISION": "DOUBLE",
    }
    for src, dst in replacements.items():
        if t.startswith(src):
            t = dst + t[len(src) :]
    if len(t) > 18:
        return t[:17] + "…"
    return t


def _estimate_card_width(table: TableDef) -> float:
    title_px = len(table.display_name) * 8.4 + 86.0
    max_row_px = 0.0
    for col in table.columns:
        type_lbl = _short_type_label(col.raw_type)
        row_px = 54.0 + len(col.name) * 7.5 + len(type_lbl) * 6.8 + 26.0
        if row_px > max_row_px:
            max_row_px = row_px
    return float(max(276, min(376, int(max(title_px, max_row_px) + 12))))


def _card_height(table: TableDef) -> float:
    row_count = max(1, len(table.columns))
    return float(_HEADER_HEIGHT + row_count * _ROW_HEIGHT + _CARD_PAD_BOTTOM)


def _assign_sugiyama_layers(schema: SchemaGraph) -> list[list[str]]:
    """Assign tables to topological parent->child layers and minimize crossings via barycenter sweeps."""
    if not schema.tables:
        return []

    keys = [t.display_name.lower() for t in schema.tables]
    parents_of: dict[str, list[str]] = {k: [] for k in keys}
    children_of: dict[str, list[str]] = {k: [] for k in keys}

    for tbl in schema.tables:
        child_k = tbl.display_name.lower()
        for fk in tbl.foreign_keys:
            target = schema.find_table(fk.ref_table, fk.ref_schema)
            if target is None:
                continue
            parent_k = target.display_name.lower()
            if parent_k == child_k:
                continue
            if parent_k not in parents_of[child_k]:
                parents_of[child_k].append(parent_k)
            if child_k not in children_of[parent_k]:
                children_of[parent_k].append(child_k)

    # Break cycles via DFS visitation order to guarantee a DAG for layer assignment
    state: dict[str, int] = dict.fromkeys(keys, 0)  # 0=unvisited, 1=active, 2=done
    back_edges: set[tuple[str, str]] = set()

    def _dfs(u: str) -> None:
        state[u] = 1
        for v in children_of[u]:
            if state[v] == 1:
                back_edges.add((u, v))
            elif state[v] == 0:
                _dfs(v)
        state[u] = 2

    for k in keys:
        if state[k] == 0:
            _dfs(k)

    dag_parents: dict[str, list[str]] = {
        v: [u for u in parents_of[v] if (u, v) not in back_edges] for v in keys
    }
    dag_children: dict[str, list[str]] = {
        u: [v for v in children_of[u] if (u, v) not in back_edges] for u in keys
    }

    memo_layer: dict[str, int] = {}

    def _longest_path(node: str, stack: set[str]) -> int:
        if node in memo_layer:
            return memo_layer[node]
        if node in stack or not dag_parents[node]:
            memo_layer[node] = 0
            return 0
        stack.add(node)
        depth = 1 + max(_longest_path(p, stack) for p in dag_parents[node])
        stack.remove(node)
        memo_layer[node] = depth
        return depth

    for k in keys:
        _longest_path(k, set())

    # Separate connected tables from completely isolated tables so large FK-less schemas stay grid-balanced
    connected_keys = [k for k in keys if parents_of[k] or children_of[k]]
    isolated_keys = [k for k in keys if not parents_of[k] and not children_of[k]]

    layer_buckets: dict[int, list[str]] = {}
    for k in connected_keys:
        layer_buckets.setdefault(memo_layer[k], []).append(k)

    ordered_layers: list[list[str]] = [layer_buckets[idx] for idx in sorted(layer_buckets)]

    if isolated_keys:
        if not ordered_layers:
            # Pure FK-less schema: wrap into columns of up to 3 tables per column
            chunk_size = 3
            for i in range(0, len(isolated_keys), chunk_size):
                ordered_layers.append(isolated_keys[i : i + chunk_size])
        else:
            # Place isolated tables into existing shortest layers or one extra column
            for iso_k in isolated_keys:
                shortest_idx = min(range(len(ordered_layers)), key=lambda idx: len(ordered_layers[idx]))
                if len(ordered_layers[shortest_idx]) >= 4:
                    ordered_layers.append([iso_k])
                else:
                    ordered_layers[shortest_idx].append(iso_k)

    # Barycenter crossing minimization (6 alternating forward/backward sweeps)
    for sweep in range(6):
        if sweep % 2 == 0:
            # Forward sweep: align layer i with parents/neighbors in layer i - 1
            for i in range(1, len(ordered_layers)):
                prev_pos = {node: idx for idx, node in enumerate(ordered_layers[i - 1])}
                current = ordered_layers[i]
                scored: list[tuple[float, int, str]] = []
                for orig_idx, node in enumerate(current):
                    neighbor_positions = [
                        prev_pos[n]
                        for n in (*dag_parents[node], *dag_children[node])
                        if n in prev_pos
                    ]
                    bary = (
                        sum(neighbor_positions) / len(neighbor_positions)
                        if neighbor_positions
                        else float(orig_idx)
                    )
                    scored.append((bary, orig_idx, node))
                scored.sort(key=lambda item: (item[0], item[1]))
                ordered_layers[i] = [item[2] for item in scored]
        else:
            # Backward sweep: align layer i with children/neighbors in layer i + 1
            for i in range(len(ordered_layers) - 2, -1, -1):
                next_pos = {node: idx for idx, node in enumerate(ordered_layers[i + 1])}
                current = ordered_layers[i]
                scored_back: list[tuple[float, int, str]] = []
                for orig_idx, node in enumerate(current):
                    neighbor_positions = [
                        next_pos[n]
                        for n in (*dag_children[node], *dag_parents[node])
                        if n in next_pos
                    ]
                    bary = (
                        sum(neighbor_positions) / len(neighbor_positions)
                        if neighbor_positions
                        else float(orig_idx)
                    )
                    scored_back.append((bary, orig_idx, node))
                scored_back.sort(key=lambda item: (item[0], item[1]))
                ordered_layers[i] = [item[2] for item in scored_back]

    return ordered_layers


def _build_bezier_path(
    x1: float,
    y1: float,
    side1: int,
    x2: float,
    y2: float,
    side2: int,
    loop_index: int = 0,
) -> str:
    """Compute smooth cubic bezier SVG path string between parent and child anchor points."""
    if side1 == side2:
        # Same-column or self-referencing loop protruding smoothly to the right
        outset = 58.0 + loop_index * 18.0
        cx1 = max(x1, x2) + outset * side1
        cx2 = cx1
        return f"M {x1:.1f} {y1:.1f} C {cx1:.1f} {y1:.1f}, {cx2:.1f} {y2:.1f}, {x2:.1f} {y2:.1f}"

    dx = abs(x2 - x1)
    ctrl_offset = max(46.0, min(140.0, dx * 0.48))
    cx1 = x1 + side1 * ctrl_offset
    cx2 = x2 + side2 * ctrl_offset
    return f"M {x1:.1f} {y1:.1f} C {cx1:.1f} {y1:.1f}, {cx2:.1f} {y2:.1f}, {x2:.1f} {y2:.1f}"


def compute_layout(schema: SchemaGraph) -> LayoutGraph:
    """Compute exact Sugiyama card boxes and row-level cubic bezier FK edge routes."""
    if not schema.tables:
        return LayoutGraph(width=680.0, height=240.0, boxes={}, layers=[], edges=[])

    table_by_key = {t.display_name.lower(): t for t in schema.tables}
    layers = _assign_sugiyama_layers(schema)

    layer_widths: list[float] = []
    layer_heights: list[float] = []
    for col_keys in layers:
        col_w = max(_estimate_card_width(table_by_key[k]) for k in col_keys)
        col_h = sum(_card_height(table_by_key[k]) for k in col_keys) + _CARD_GAP_Y * max(0, len(col_keys) - 1)
        layer_widths.append(col_w)
        layer_heights.append(col_h)

    max_col_height = max(layer_heights) if layer_heights else 200.0
    top_area = _CANVAS_MARGIN_Y + _BANNER_HEIGHT + 24.0

    boxes: dict[str, TableBox] = {}
    cursor_x = float(_CANVAS_MARGIN_X)

    for layer_idx, col_keys in enumerate(layers):
        col_w = layer_widths[layer_idx]
        col_h = layer_heights[layer_idx]
        cursor_y = top_area + (max_col_height - col_h) / 2.0

        for k in col_keys:
            tbl = table_by_key[k]
            card_h = _card_height(tbl)
            col_y_map: dict[str, float] = {}
            for row_idx, col in enumerate(tbl.columns):
                row_center_y = cursor_y + _HEADER_HEIGHT + row_idx * _ROW_HEIGHT + (_ROW_HEIGHT / 2.0)
                col_y_map[col.name.lower()] = row_center_y

            boxes[k] = TableBox(
                table=tbl,
                layer=layer_idx,
                x=round(cursor_x, 1),
                y=round(cursor_y, 1),
                width=round(col_w, 1),
                height=round(card_h, 1),
                col_y=col_y_map,
            )
            cursor_y += card_h + _CARD_GAP_Y

        cursor_x += col_w + _LAYER_GAP_X

    total_width = max(760.0, cursor_x - _LAYER_GAP_X + _CANVAS_MARGIN_X)
    total_height = top_area + max_col_height + _CANVAS_MARGIN_Y + 18.0

    edges: list[EdgeRoute] = []
    same_layer_counter = 0

    for tbl in schema.tables:
        child_key = tbl.display_name.lower()
        child_box = boxes[child_key]
        pk_tuple_low = tuple(c.lower() for c in tbl.primary_key)

        for fk in tbl.foreign_keys:
            target_tbl = schema.find_table(fk.ref_table, fk.ref_schema)
            if target_tbl is None:
                continue
            parent_key = target_tbl.display_name.lower()
            parent_box = boxes.get(parent_key)
            if parent_box is None:
                continue

            child_col_name = fk.columns[0] if fk.columns else ""
            parent_col_name = (
                fk.ref_columns[0]
                if fk.ref_columns
                else (target_tbl.primary_key[0] if target_tbl.primary_key else "id")
            )

            y2 = child_box.col_y.get(child_col_name.lower(), child_box.y + _HEADER_HEIGHT / 2.0)
            y1 = parent_box.col_y.get(parent_col_name.lower(), parent_box.y + _HEADER_HEIGHT / 2.0)

            if parent_box.layer < child_box.layer:
                x1 = parent_box.x + parent_box.width
                parent_side = 1
                x2 = child_box.x
                child_side = -1
                loop_idx = 0
            elif parent_box.layer > child_box.layer:
                x1 = parent_box.x
                parent_side = -1
                x2 = child_box.x + child_box.width
                child_side = 1
                loop_idx = 0
            else:
                x1 = parent_box.x + parent_box.width
                parent_side = 1
                x2 = child_box.x + child_box.width
                child_side = 1
                loop_idx = same_layer_counter
                same_layer_counter += 1
                total_width = max(total_width, x1 + 88.0 + loop_idx * 18.0)

            fk_cols_low = tuple(c.lower() for c in fk.columns)
            first_col_obj: ColumnDef | None = tbl.get_column(child_col_name) if child_col_name else None
            is_one_to_one = (len(fk_cols_low) == 1 and bool(first_col_obj and first_col_obj.unique)) or (
                bool(pk_tuple_low) and fk_cols_low == pk_tuple_low
            )
            is_optional = any(
                (c_obj := tbl.get_column(c_name)) is not None and c_obj.nullable for c_name in fk.columns
            )

            path_d = _build_bezier_path(x1, y1, parent_side, x2, y2, child_side, loop_index=loop_idx)
            edges.append(
                EdgeRoute(
                    fk=fk,
                    parent_table=target_tbl.display_name,
                    parent_col=parent_col_name,
                    child_table=tbl.display_name,
                    child_col=child_col_name,
                    x1=x1,
                    y1=y1,
                    parent_side=parent_side,
                    x2=x2,
                    y2=y2,
                    child_side=child_side,
                    path_d=path_d,
                    is_one_to_one=is_one_to_one,
                    is_optional=is_optional,
                )
            )

    return LayoutGraph(
        width=round(total_width, 1),
        height=round(total_height, 1),
        boxes=boxes,
        layers=layers,
        edges=edges,
    )


def _render_crows_foot_glyphs(edge: EdgeRoute, color: str, bg_fill: str) -> str:
    """Render crisp vector 1-side double bars and *-side crow's-foot / optionality ring."""
    parts: list[str] = []
    # Parent (1) side: two perpendicular bars at 5px and 9px from parent card border
    p_dir = edge.parent_side
    px_a = edge.x1 + p_dir * 5.0
    px_b = edge.x1 + p_dir * 9.0
    parts.append(
        f'<line class="ddl-glyph-parent-a" x1="{px_a:.1f}" y1="{edge.y1 - 5.0:.1f}" '
        f'x2="{px_a:.1f}" y2="{edge.y1 + 5.0:.1f}" stroke="{color}" stroke-width="1.6" />'
    )
    parts.append(
        f'<line class="ddl-glyph-parent-b" x1="{px_b:.1f}" y1="{edge.y1 - 5.0:.1f}" '
        f'x2="{px_b:.1f}" y2="{edge.y1 + 5.0:.1f}" stroke="{color}" stroke-width="1.6" />'
    )

    # Child (* or 1) side
    c_dir = edge.child_side  # -1 means protrudes left of child card
    neck_x = edge.x2 + c_dir * 11.0
    ring_x = edge.x2 + c_dir * 15.5

    if edge.is_one_to_one:
        bar_x = edge.x2 + c_dir * 6.0
        parts.append(
            f'<line class="ddl-glyph-child-bar" x1="{bar_x:.1f}" y1="{edge.y2 - 5.0:.1f}" '
            f'x2="{bar_x:.1f}" y2="{edge.y2 + 5.0:.1f}" stroke="{color}" stroke-width="1.6" />'
        )
    else:
        # 3-prong crow's foot fanning from neck_x onto child card border edge.x2
        parts.append(
            f'<path class="ddl-glyph-crow" '
            f'd="M {neck_x:.1f} {edge.y2:.1f} L {edge.x2:.1f} {edge.y2 - 5.5:.1f} '
            f'M {neck_x:.1f} {edge.y2:.1f} L {edge.x2:.1f} {edge.y2:.1f} '
            f'M {neck_x:.1f} {edge.y2:.1f} L {edge.x2:.1f} {edge.y2 + 5.5:.1f}" '
            f'stroke="{color}" stroke-width="1.6" stroke-linecap="round" fill="none" />'
        )

    if edge.is_optional:
        parts.append(
            f'<circle class="ddl-glyph-opt" cx="{ring_x:.1f}" cy="{edge.y2:.1f}" r="3.2" '
            f'fill="{bg_fill}" stroke="{color}" stroke-width="1.5" />'
        )
    else:
        parts.append(
            f'<line class="ddl-glyph-req" x1="{ring_x:.1f}" y1="{edge.y2 - 5.0:.1f}" '
            f'x2="{ring_x:.1f}" y2="{edge.y2 + 5.0:.1f}" stroke="{color}" stroke-width="1.6" />'
        )
    return "".join(parts)


def render_erd_svg(
    schema: SchemaGraph,
    *,
    theme: str = "midnight",
    animate: bool = True,
    title: str | None = None,
) -> str:
    """Render a zero-JS, pure-CSS animated dark-glass vector SVG ER diagram."""
    palette = THEMES.get(theme.lower(), THEMES["midnight"])
    layout = compute_layout(schema)
    w = layout.width
    h = layout.height

    esc_title = html.escape(title or schema.source_name)
    esc_dialect = html.escape(schema.dialect.upper())
    table_count = len(schema.tables)
    rel_count = len(layout.edges)

    anim_css = ""
    if animate:
        anim_css = """
      @keyframes ddlDataflow {
        from { stroke-dashoffset: 180; }
        to   { stroke-dashoffset: 0; }
      }
      .ddl-edge-pulse {
        stroke-dasharray: 14 166;
        animation: ddlDataflow 4.2s linear infinite;
      }
      @media (prefers-reduced-motion: reduce) {
        .ddl-edge-pulse { animation: none; opacity: 0; }
      }"""

    svg: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.0f} {h:.0f}" '
        f'width="{w:.0f}" height="{h:.0f}" role="img" '
        f'aria-label="ER Diagram for {esc_title}">',
        "  <defs>",
        f'    <linearGradient id="ddl-bg" x1="0%" y1="0%" x2="100%" y2="100%">'
        f'<stop offset="0%" stop-color="{palette.bg_start}" />'
        f'<stop offset="100%" stop-color="{palette.bg_end}" />'
        "</linearGradient>",
        f'    <linearGradient id="ddl-hdr" x1="0%" y1="0%" x2="100%" y2="0%">'
        f'<stop offset="0%" stop-color="{palette.header_start}" />'
        f'<stop offset="100%" stop-color="{palette.header_end}" />'
        "</linearGradient>",
        f'    <linearGradient id="ddl-accent" x1="0%" y1="0%" x2="100%" y2="0%">'
        f'<stop offset="0%" stop-color="{palette.accent_start}" />'
        f'<stop offset="100%" stop-color="{palette.accent_end}" />'
        "</linearGradient>",
        '    <pattern id="ddl-grid" width="24" height="24" patternUnits="userSpaceOnUse">',
        f'      <circle cx="2" cy="2" r="1.15" fill="{palette.grid_dot}" />',
        "    </pattern>",
        '    <filter id="ddl-shadow" x="-8%" y="-8%" width="116%" height="120%">',
        '      <feDropShadow dx="0" dy="8" stdDeviation="7" flood-color="#000000" flood-opacity="0.46" />',
        "    </filter>",
        "    <style><![CDATA[",
        "      .ddl-font-ui { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Inter, Roboto, sans-serif; }",
        "      .ddl-font-mono { font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; }",
        "      .ddl-table { transition: opacity 0.18s ease; }",
        "      .ddl-edge { transition: opacity 0.18s ease; }",
        anim_css,
        "    ]]></style>",
        "  </defs>",
        f'  <rect width="{w:.0f}" height="{h:.0f}" rx="14" fill="url(#ddl-bg)" />',
        f'  <rect width="{w:.0f}" height="{h:.0f}" rx="14" fill="url(#ddl-grid)" />',
    ]

    # Top Title & Legend Glass Banner
    bx = float(_CANVAS_MARGIN_X)
    by = float(_CANVAS_MARGIN_Y)
    bw = w - 2.0 * _CANVAS_MARGIN_X
    svg.append(
        f'  <g class="ddl-banner">'
        f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{_BANNER_HEIGHT - 12}" rx="10" '
        f'fill="{palette.banner_bg}" fill-opacity="0.9" stroke="{palette.banner_border}" stroke-width="1.2" />'
        f'<rect x="{bx + 14:.1f}" y="{by + 15:.1f}" width="8" height="26" rx="3" fill="url(#ddl-accent)" />'
        f'<text x="{bx + 32:.1f}" y="{by + 27:.1f}" class="ddl-font-ui" font-size="14" font-weight="700" '
        f'fill="{palette.text_primary}">{esc_title}</text>'
        f'<text x="{bx + 32:.1f}" y="{by + 44:.1f}" class="ddl-font-mono" font-size="11" '
        f'fill="{palette.text_muted}">{esc_dialect}  ·  {table_count} TABLES  ·  {rel_count} FOREIGN KEYS  ·  ddlcanvas</text>'
    )

    # Legend pills on right side of banner
    lx = bx + bw - 262.0
    if lx > bx + 310.0:
        svg.append(
            f'<rect x="{lx:.1f}" y="{by + 18:.1f}" width="32" height="18" rx="4" '
            f'fill="{palette.pk_bg}" stroke="{palette.pk_border}" stroke-width="1" />'
            f'<text x="{lx + 16:.1f}" y="{by + 30.5:.1f}" text-anchor="middle" class="ddl-font-mono" '
            f'font-size="10" font-weight="700" fill="{palette.pk_text}">PK</text>'
            f'<text x="{lx + 38:.1f}" y="{by + 31:.1f}" class="ddl-font-ui" font-size="11" '
            f'fill="{palette.text_secondary}">Primary</text>'
            f'<rect x="{lx + 92:.1f}" y="{by + 18:.1f}" width="32" height="18" rx="4" '
            f'fill="{palette.fk_bg}" stroke="{palette.fk_border}" stroke-width="1" />'
            f'<text x="{lx + 108:.1f}" y="{by + 30.5:.1f}" text-anchor="middle" class="ddl-font-mono" '
            f'font-size="10" font-weight="700" fill="{palette.fk_text}">FK</text>'
            f'<text x="{lx + 130:.1f}" y="{by + 31:.1f}" class="ddl-font-ui" font-size="11" '
            f'fill="{palette.text_secondary}">Foreign</text>'
            f'<text x="{lx + 186:.1f}" y="{by + 31:.1f}" class="ddl-font-mono" font-size="11" '
            f'fill="{palette.accent_start}">1 ──&lt; *</text>'
        )
    svg.append("  </g>")

    if not schema.tables:
        svg.append(
            f'  <text x="{w / 2:.1f}" y="{h / 2 + 24:.1f}" text-anchor="middle" '
            f'class="ddl-font-ui" font-size="14" fill="{palette.text_muted}">'
            "No CREATE TABLE definitions found in input.</text>"
        )
        svg.append("</svg>")
        return "\n".join(svg)

    # Layer 1: FK Bezier Edges & Animated Pulse Overlays
    svg.append('  <g class="ddl-edges-layer">')
    for idx, edge in enumerate(layout.edges):
        esc_parent = html.escape(edge.parent_table)
        esc_child = html.escape(edge.child_table)
        esc_pcol = html.escape(edge.parent_col)
        esc_ccol = html.escape(edge.child_col)
        delay_s = (idx * 0.45) % 3.6
        svg.append(
            f'    <g class="ddl-edge" data-edge-index="{idx}" '
            f'data-parent="{esc_parent}" data-parent-col="{esc_pcol}" '
            f'data-child="{esc_child}" data-child-col="{esc_ccol}">'
        )
        svg.append(
            f'      <path class="ddl-edge-base" d="{edge.path_d}" fill="none" '
            f'stroke="{palette.edge_base}" stroke-width="1.75" stroke-opacity="0.56" />'
        )
        if animate:
            svg.append(
                f'      <path class="ddl-edge-pulse" d="{edge.path_d}" fill="none" '
                f'stroke="{palette.edge_pulse}" stroke-width="2.35" stroke-linecap="round" '
                f'stroke-opacity="0.95" style="animation-delay: -{delay_s:.2f}s" />'
            )
        svg.append(f"      {_render_crows_foot_glyphs(edge, palette.edge_base, palette.bg_end)}")
        svg.append("    </g>")
    svg.append("  </g>")

    # Layer 2: Table Cards
    svg.append('  <g class="ddl-tables-layer">')
    for layer_keys in layout.layers:
        for t_key in layer_keys:
            box = layout.boxes[t_key]
            tbl = box.table
            tx, ty, tw, th = box.x, box.y, box.width, box.height
            esc_tname = html.escape(tbl.display_name)
            fk_set = tbl.fk_column_names
            clip_id = "clip-" + re.sub(r"[^A-Za-z0-9_-]", "_", t_key)

            svg.append(
                f'    <g class="ddl-table" data-table="{esc_tname}" '
                f'data-x="{tx:.1f}" data-y="{ty:.1f}" data-w="{tw:.1f}" data-h="{th:.1f}">'
            )
            svg.append(
                f'      <clipPath id="{clip_id}">'
                f'<rect x="{tx:.1f}" y="{ty:.1f}" width="{tw:.1f}" height="{th:.1f}" rx="10" />'
                f"</clipPath>"
            )
            # Card body with drop shadow
            svg.append(
                f'      <rect x="{tx:.1f}" y="{ty:.1f}" width="{tw:.1f}" height="{th:.1f}" rx="10" '
                f'fill="{palette.card_bg}" filter="url(#ddl-shadow)" />'
            )
            svg.append(f'      <g clip-path="url(#{clip_id})">')
            # Header fill & top accent strip
            svg.append(
                f'        <rect x="{tx:.1f}" y="{ty:.1f}" width="{tw:.1f}" height="{_HEADER_HEIGHT}" '
                f'fill="url(#ddl-hdr)" />'
                f'        <rect x="{tx:.1f}" y="{ty:.1f}" width="{tw:.1f}" height="2.6" '
                f'fill="url(#ddl-accent)" />'
                f'        <line x1="{tx:.1f}" y1="{ty + _HEADER_HEIGHT:.1f}" '
                f'x2="{tx + tw:.1f}" y2="{ty + _HEADER_HEIGHT:.1f}" '
                f'stroke="{palette.card_border}" stroke-width="1.1" />'
            )
            # Table icon + title + column count badge
            svg.append(
                f'        <rect x="{tx + 12:.1f}" y="{ty + 13:.1f}" width="12" height="14" rx="2.5" '
                f'fill="none" stroke="{palette.accent_start}" stroke-width="1.5" />'
                f'        <line x1="{tx + 12:.1f}" y1="{ty + 18:.1f}" x2="{tx + 24:.1f}" y2="{ty + 18:.1f}" '
                f'stroke="{palette.accent_start}" stroke-width="1.3" />'
                f'        <text x="{tx + 31:.1f}" y="{ty + 25:.1f}" class="ddl-font-mono" '
                f'font-size="13" font-weight="700" fill="{palette.text_primary}">{esc_tname}</text>'
                f'        <text x="{tx + tw - 12:.1f}" y="{ty + 24.5:.1f}" text-anchor="end" '
                f'class="ddl-font-mono" font-size="10.5" fill="{palette.text_muted}">'
                f"{len(tbl.columns)} cols</text>"
            )

            # Column rows
            for r_idx, col in enumerate(tbl.columns):
                ry = ty + _HEADER_HEIGHT + r_idx * _ROW_HEIGHT
                cy_mid = ry + _ROW_HEIGHT / 2.0
                if r_idx % 2 == 1:
                    svg.append(
                        f'        <rect x="{tx:.1f}" y="{ry:.1f}" width="{tw:.1f}" height="{_ROW_HEIGHT}" '
                        f'fill="{palette.row_alt}" fill-opacity="0.65" />'
                    )

                is_pk = col.primary_key
                is_fk = col.name.lower() in fk_set
                badge_x = tx + 11.0
                name_x = tx + 46.0

                if is_pk and is_fk:
                    name_x = tx + 74.0
                    svg.append(
                        f'        <rect x="{badge_x:.1f}" y="{ry + 5:.1f}" width="26" height="16" rx="3.5" '
                        f'fill="{palette.pk_bg}" stroke="{palette.pk_border}" stroke-width="0.9" />'
                        f'        <text x="{badge_x + 13:.1f}" y="{ry + 16.5:.1f}" text-anchor="middle" '
                        f'class="ddl-font-mono" font-size="9.5" font-weight="700" fill="{palette.pk_text}">PK</text>'
                        f'        <rect x="{badge_x + 30:.1f}" y="{ry + 5:.1f}" width="26" height="16" rx="3.5" '
                        f'fill="{palette.fk_bg}" stroke="{palette.fk_border}" stroke-width="0.9" />'
                        f'        <text x="{badge_x + 43:.1f}" y="{ry + 16.5:.1f}" text-anchor="middle" '
                        f'class="ddl-font-mono" font-size="9.5" font-weight="700" fill="{palette.fk_text}">FK</text>'
                    )
                elif is_pk:
                    svg.append(
                        f'        <rect x="{badge_x:.1f}" y="{ry + 5:.1f}" width="26" height="16" rx="3.5" '
                        f'fill="{palette.pk_bg}" stroke="{palette.pk_border}" stroke-width="0.9" />'
                        f'        <text x="{badge_x + 13:.1f}" y="{ry + 16.5:.1f}" text-anchor="middle" '
                        f'class="ddl-font-mono" font-size="9.5" font-weight="700" fill="{palette.pk_text}">PK</text>'
                    )
                elif is_fk:
                    svg.append(
                        f'        <rect x="{badge_x:.1f}" y="{ry + 5:.1f}" width="26" height="16" rx="3.5" '
                        f'fill="{palette.fk_bg}" stroke="{palette.fk_border}" stroke-width="0.9" />'
                        f'        <text x="{badge_x + 13:.1f}" y="{ry + 16.5:.1f}" text-anchor="middle" '
                        f'class="ddl-font-mono" font-size="9.5" font-weight="700" fill="{palette.fk_text}">FK</text>'
                    )
                elif col.unique:
                    svg.append(
                        f'        <text x="{badge_x + 13:.1f}" y="{ry + 16.5:.1f}" text-anchor="middle" '
                        f'class="ddl-font-mono" font-size="9.5" font-weight="700" fill="{palette.uq_text}">UQ</text>'
                    )
                elif not col.nullable:
                    svg.append(
                        f'        <circle cx="{badge_x + 13:.1f}" cy="{cy_mid:.1f}" r="2.3" '
                        f'fill="{palette.accent_start}" fill-opacity="0.7" />'
                    )

                esc_cname = html.escape(col.name)
                esc_ctype = html.escape(_short_type_label(col.raw_type))
                null_suffix = "" if not col.nullable else "?"
                name_color = palette.text_primary if (is_pk or is_fk) else palette.text_secondary
                name_weight = "600" if is_pk else "400"

                svg.append(
                    f'        <text x="{name_x:.1f}" y="{ry + 17:.1f}" class="ddl-font-mono" '
                    f'font-size="11.5" font-weight="{name_weight}" fill="{name_color}">{esc_cname}</text>'
                    f'        <text x="{tx + tw - 12:.1f}" y="{ry + 17:.1f}" text-anchor="end" '
                    f'class="ddl-font-mono" font-size="10.5" fill="{palette.text_muted}">'
                    f"{esc_ctype}{null_suffix}</text>"
                )

            svg.append("      </g>")
            # Outer crisp border on top of clip
            svg.append(
                f'      <rect class="ddl-card-border" x="{tx:.1f}" y="{ty:.1f}" '
                f'width="{tw:.1f}" height="{th:.1f}" rx="10" fill="none" '
                f'stroke="{palette.card_border}" stroke-width="1.3" />'
            )
            svg.append("    </g>")

    svg.append("  </g>")
    svg.append("</svg>")
    return "\n".join(svg)


def _mermaid_ident(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", name)


def _mermaid_type(raw_type: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", raw_type.strip()).strip("_")
    return cleaned or "ANY"


def render_mermaid(schema: SchemaGraph) -> str:
    """Export the SchemaGraph as a valid Mermaid erDiagram block."""
    lines: list[str] = ["erDiagram"]
    for tbl in schema.tables:
        child_id = _mermaid_ident(tbl.display_name)
        pk_low = tuple(c.lower() for c in tbl.primary_key)
        for fk in tbl.foreign_keys:
            target = schema.find_table(fk.ref_table, fk.ref_schema)
            parent_id = _mermaid_ident(target.display_name if target else fk.ref_table)
            fk_low = tuple(c.lower() for c in fk.columns)
            first_col = tbl.get_column(fk.columns[0]) if fk.columns else None
            is_one = (len(fk_low) == 1 and bool(first_col and first_col.unique)) or (
                bool(pk_low) and fk_low == pk_low
            )
            is_opt = any((c := tbl.get_column(cn)) is not None and c.nullable for cn in fk.columns)
            if is_one:
                rel_op = "||--o|" if is_opt else "||--||"
            else:
                rel_op = "||--o{" if is_opt else "||--|{"
            label = ", ".join(fk.columns)
            lines.append(f'    {parent_id} {rel_op} {child_id} : "{label}"')

    for tbl in schema.tables:
        t_id = _mermaid_ident(tbl.display_name)
        fk_set = tbl.fk_column_names
        lines.append(f"    {t_id} {{")
        for col in tbl.columns:
            m_type = _mermaid_type(col.raw_type)
            m_col = _mermaid_ident(col.name)
            tags: list[str] = []
            if col.primary_key:
                tags.append("PK")
            if col.name.lower() in fk_set:
                tags.append("FK")
            elif col.unique:
                tags.append("UK")
            tag_suffix = f" {','.join(tags)}" if tags else ""
            lines.append(f"        {m_type} {m_col}{tag_suffix}")
        lines.append("    }")

    return "\n".join(lines)


def _dbml_ident(name: str) -> str:
    if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name):
        return name
    return f'"{name}"'


def render_dbml(schema: SchemaGraph) -> str:
    """Export the SchemaGraph as DBML (Database Markup Language)."""
    blocks: list[str] = []
    ref_lines: list[str] = []

    for tbl in schema.tables:
        t_header = f"Table {_dbml_ident(tbl.display_name)} {{"
        t_lines: list[str] = [t_header]
        composite_pk = len(tbl.primary_key) > 1

        for col in tbl.columns:
            settings: list[str] = []
            if col.primary_key and not composite_pk:
                settings.append("pk")
            if col.auto_increment:
                settings.append("increment")
            if not col.nullable and not col.primary_key:
                settings.append("not null")
            if col.unique and not col.primary_key:
                settings.append("unique")
            if col.default is not None:
                d_val = col.default
                if not (d_val.startswith("'") and d_val.endswith("'")) and not re.match(
                    r"^(?:TRUE|FALSE|-?\d+(?:\.\d+)?)$", d_val, flags=re.IGNORECASE
                ):
                    settings.append(f"default: `{d_val}`")
                else:
                    settings.append(f"default: {d_val}")

            attr_str = f" [{', '.join(settings)}]" if settings else ""
            dbml_type = re.sub(r"\s+", "_", col.raw_type.strip().lower())
            t_lines.append(f"  {_dbml_ident(col.name)} {dbml_type}{attr_str}")

        explicit_indexes = [idx for idx in tbl.indexes if not idx.implicit]
        if composite_pk or explicit_indexes:
            t_lines.append("")
            t_lines.append("  Indexes {")
            if composite_pk:
                pk_expr = ", ".join(_dbml_ident(c) for c in tbl.primary_key)
                t_lines.append(f"    ({pk_expr}) [pk]")
            for idx in explicit_indexes:
                idx_opts: list[str] = [f"name: '{idx.name}'"]
                if idx.unique:
                    idx_opts.insert(0, "unique")
                if len(idx.columns) == 1:
                    col_expr = _dbml_ident(idx.columns[0])
                else:
                    col_expr = "(" + ", ".join(_dbml_ident(c) for c in idx.columns) + ")"
                t_lines.append(f"    {col_expr} [{', '.join(idx_opts)}]")
            t_lines.append("  }")

        t_lines.append("}")
        blocks.append("\n".join(t_lines))

        for fk in tbl.foreign_keys:
            target = schema.find_table(fk.ref_table, fk.ref_schema)
            target_name = _dbml_ident(target.display_name if target else fk.ref_table)
            src_name = _dbml_ident(tbl.display_name)
            if len(fk.columns) == 1 and len(fk.ref_columns) == 1:
                lhs = f"{src_name}.{_dbml_ident(fk.columns[0])}"
                rhs = f"{target_name}.{_dbml_ident(fk.ref_columns[0])}"
            else:
                lhs = f"{src_name}.({', '.join(_dbml_ident(c) for c in fk.columns)})"
                rhs = f"{target_name}.({', '.join(_dbml_ident(c) for c in fk.ref_columns)})"
            fk_opts: list[str] = []
            if fk.on_delete != "NO ACTION":
                fk_opts.append(f"delete: {fk.on_delete.lower()}")
            if fk.on_update != "NO ACTION":
                fk_opts.append(f"update: {fk.on_update.lower()}")
            opt_suffix = f" [{', '.join(fk_opts)}]" if fk_opts else ""
            ref_lines.append(f"Ref: {lhs} > {rhs}{opt_suffix}")

    if ref_lines:
        blocks.append("\n".join(ref_lines))
    return "\n\n".join(blocks)
