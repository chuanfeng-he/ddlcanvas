"""Deterministic Kahn-topological synthetic seed data generator (SQL INSERTs & JSONL)."""

from __future__ import annotations

import json
import random
import re
from typing import Any

from ddlcanvas.ddl_parser import ColumnDef, SchemaGraph, TableDef

_ORG_NAMES = (
    "Acme Robotics",
    "Nimbus Labs",
    "Orbit Compute",
    "Vertex Systems",
    "Helios Analytics",
    "Pulse Foundry",
    "Strata Cloud",
    "Vector Lattice",
)

_PERSON_FIRST = ("Alex", "Maya", "Jordan", "Sam", "Elena", "Liam", "Priya", "Noah")
_PERSON_LAST = ("Rivera", "Chen", "Patel", "Kim", "banerjee", "Morales", "Tanaka", "Silva")
_AGENT_NAMES = (
    "Schema Co-Pilot",
    "Incident Triage Agent",
    "Billing Reconciler",
    "SQL Query Planner",
    "Release Guardrail",
    "Trace Summarizer",
)
_MODELS = ("claude-3-7-sonnet", "gpt-4.1", "gemini-2.5-pro", "claude-3-5-haiku")
_STATUS_DEFAULTS = ("active", "succeeded", "pending", "completed")
_ROLES = ("owner", "admin", "member", "viewer")
_EVENT_ACTIONS = (
    "agent.run.completed",
    "apikey.rotated",
    "invoice.finalized",
    "org.member.invited",
    "schema.audit.passed",
)
_EXAMPLE_DOMAINS = ("acme.example", "nimbus.example", "orbit.example", "strata.example")


def topological_sort_tables(schema: SchemaGraph) -> tuple[list[TableDef], bool]:
    """Order tables via Kahn's topological sort (parents before children).

    Returns (ordered_tables, has_cycle).
    """
    table_by_key: dict[str, TableDef] = {t.display_name.lower(): t for t in schema.tables}
    order_index: dict[str, int] = {t.display_name.lower(): idx for idx, t in enumerate(schema.tables)}
    in_degree: dict[str, int] = dict.fromkeys(table_by_key, 0)
    children_of: dict[str, list[str]] = {k: [] for k in table_by_key}

    for tbl in schema.tables:
        child_k = tbl.display_name.lower()
        seen_parents: set[str] = set()
        for fk in tbl.foreign_keys:
            target = schema.find_table(fk.ref_table, fk.ref_schema)
            if target is None:
                continue
            parent_k = target.display_name.lower()
            if parent_k == child_k or parent_k in seen_parents:
                continue
            seen_parents.add(parent_k)
            children_of[parent_k].append(child_k)
            in_degree[child_k] += 1

    ready = sorted([k for k, deg in in_degree.items() if deg == 0], key=lambda k: order_index[k])
    ordered_keys: list[str] = []

    while ready:
        curr = ready.pop(0)
        ordered_keys.append(curr)
        newly_ready: list[str] = []
        for child_k in children_of[curr]:
            in_degree[child_k] -= 1
            if in_degree[child_k] == 0:
                newly_ready.append(child_k)
        if newly_ready:
            ready.extend(newly_ready)
            ready.sort(key=lambda k: order_index[k])

    has_cycle = len(ordered_keys) < len(schema.tables)
    if has_cycle:
        remaining = [k for k in table_by_key if k not in set(ordered_keys)]
        remaining.sort(key=lambda k: order_index[k])
        ordered_keys.extend(remaining)

    return [table_by_key[k] for k in ordered_keys], has_cycle


def _deterministic_uuid(rng: random.Random) -> str:
    b = bytearray(rng.getrandbits(8) for _ in range(16))
    b[6] = (b[6] & 0x0F) | 0x40  # UUIDv4
    b[8] = (b[8] & 0x3F) | 0x80  # RFC 4122 variant
    hx = b.hex()
    return f"{hx[0:8]}-{hx[8:12]}-{hx[12:16]}-{hx[16:20]}-{hx[20:32]}"


def _extract_char_limit(raw_type: str) -> int | None:
    m = re.search(r"\b(?:VARCHAR|CHAR|CHARACTER\s+VARYING|NVARCHAR)\s*\(\s*(\d+)\s*\)", raw_type, flags=re.IGNORECASE)
    if m:
        return int(m.group(1))
    return None


def _extract_check_in_values(table: TableDef, col: ColumnDef) -> list[str]:
    """Extract allowed string literals from CHECK (col IN ('a', 'b', ...)) if present."""
    candidates: list[str] = []
    if col.check_expr:
        candidates.append(col.check_expr)
    for chk in table.checks:
        candidates.append(chk.expression)

    escaped_col = re.escape(col.name)
    pattern = re.compile(
        rf'\b["`\[]?{escaped_col}["`\]]?\s+IN\s*\(([^)]+)\)',
        flags=re.IGNORECASE,
    )
    for expr in candidates:
        m = pattern.search(expr)
        if m:
            literals = re.findall(r"'((?:[^']|'')*)'", m.group(1))
            if literals:
                return [lit.replace("''", "'") for lit in literals]
    return []


def _truncate_str(value: str, limit: int | None) -> str:
    if limit is not None and limit > 0 and len(value) > limit:
        return value[:limit]
    return value


def _synthesize_scalar(
    table: TableDef,
    col: ColumnDef,
    row_index: int,
    rng: random.Random,
) -> Any:
    """Generate a realistic, deterministic scalar value matching column semantics and SQL type."""
    allowed = _extract_check_in_values(table, col)
    if allowed:
        return allowed[(row_index - 1) % len(allowed)]

    cname = col.name.lower()
    btype = col.base_type.upper()
    tname = table.name.lower()
    char_limit = _extract_char_limit(col.raw_type)

    # 1. UUID types or *_uuid columns
    if btype == "UUID" or cname.endswith("_uuid") or (cname == "id" and "UUID" in col.raw_type.upper()):
        return _deterministic_uuid(rng)

    # 2. Integer types
    if btype in (
        "INT",
        "INTEGER",
        "INT4",
        "INT2",
        "INT8",
        "BIGINT",
        "SMALLINT",
        "TINYINT",
        "MEDIUMINT",
        "SERIAL",
        "BIGSERIAL",
        "SMALLSERIAL",
    ):
        if col.primary_key or col.unique or cname == "id":
            return row_index
        if "cents" in cname:
            return 1500 * row_index + rng.choice((0, 400, 900, 2500))
        if "tokens" in cname:
            return 320 + rng.randint(40, 2400)
        if "port" in cname:
            return 8000 + row_index
        if "count" in cname or "qty" in cname or "quantity" in cname:
            return rng.randint(1, 25)
        return row_index * 10 + rng.randint(1, 9)

    # 3. Boolean types
    if btype in ("BOOLEAN", "BOOL"):
        return (row_index % 4) != 0

    # 4. Exact Decimal / Numeric / Float types
    if btype in ("NUMERIC", "DECIMAL", "FLOAT", "FLOAT4", "FLOAT8", "REAL", "DOUBLE", "DOUBLE PRECISION"):
        if "temperature" in cname:
            return round(0.1 * ((row_index % 7) + 1), 2)
        if "cost" in cname:
            return round(0.0025 * row_index + rng.uniform(0.001, 0.045), 4)
        return round(19.0 * row_index + 0.99, 2)

    # 5. Date / Time / Timestamp types
    if btype in ("TIMESTAMPTZ", "TIMESTAMP", "TIMESTAMP WITH TIME ZONE", "TIMESTAMP WITHOUT TIME ZONE", "DATETIME"):
        day = ((row_index - 1) % 28) + 1
        hour = (row_index * 3) % 24
        minute = (row_index * 7) % 60
        return f"2026-02-{day:02d}T{hour:02d}:{minute:02d}:00Z"

    if btype == "DATE" or cname.endswith("_date"):
        day = ((row_index - 1) % 28) + 1
        return f"2026-02-{day:02d}"

    if btype in ("TIME", "TIME WITH TIME ZONE", "TIME WITHOUT TIME ZONE"):
        hour = (row_index * 2) % 24
        return f"{hour:02d}:15:00"

    # 6. JSON / JSONB
    if btype in ("JSON", "JSONB") or cname in ("metadata", "payload", "config", "tags"):
        return json.dumps({"seed_idx": row_index, "source": "ddlcanvas"}, separators=(",", ":"))

    # 7. Semantic string columns
    first = _PERSON_FIRST[(row_index - 1) % len(_PERSON_FIRST)]
    last = _PERSON_LAST[(row_index - 1) % len(_PERSON_LAST)].capitalize()
    domain = _EXAMPLE_DOMAINS[(row_index - 1) % len(_EXAMPLE_DOMAINS)]

    if "email" in cname:
        val = f"{first.lower()}.{last.lower()}{row_index}@{domain}"
        return _truncate_str(val, char_limit)

    if cname in ("period_month", "billing_month") or (char_limit == 7 and "month" in cname):
        month = ((row_index - 1) % 12) + 1
        return _truncate_str(f"2026-{month:02d}", char_limit)

    if "slug" in cname or "handle" in cname:
        org_slug = _ORG_NAMES[(row_index - 1) % len(_ORG_NAMES)].lower().replace(" ", "-")
        return _truncate_str(f"{org_slug}-{row_index}", char_limit)

    if cname in ("full_name", "display_name", "author_name"):
        return _truncate_str(f"{first} {last}", char_limit)

    if cname == "username":
        return _truncate_str(f"{first.lower()}_{row_index}", char_limit)

    if cname == "name" or cname.endswith("_name") or cname == "title":
        if "org" in tname or "tenant" in tname or "company" in tname:
            base = _ORG_NAMES[(row_index - 1) % len(_ORG_NAMES)]
        elif "agent" in tname or "bot" in tname or "workflow" in tname:
            base = _AGENT_NAMES[(row_index - 1) % len(_AGENT_NAMES)]
        elif "user" in tname or "member" in tname or "customer" in tname:
            base = f"{first} {last}"
        else:
            base = f"{table.name.capitalize()} {row_index}"
        suffix = f" {row_index}" if col.unique else ""
        return _truncate_str(f"{base}{suffix}", char_limit)

    if "model" in cname:
        return _truncate_str(_MODELS[(row_index - 1) % len(_MODELS)], char_limit)

    if "role" in cname:
        return _truncate_str(_ROLES[(row_index - 1) % len(_ROLES)], char_limit)

    if "status" in cname or "state" in cname:
        return _truncate_str(_STATUS_DEFAULTS[(row_index - 1) % len(_STATUS_DEFAULTS)], char_limit)

    if "password_hash" in cname or cname.endswith("_hash"):
        digest = f"{rng.getrandbits(64):016x}"
        return _truncate_str(f"$argon2id$v=19$demo${row_index:04d}${digest}", char_limit)

    if "prefix" in cname:
        return _truncate_str(f"ddl_pub_{row_index:04d}", char_limit)

    if "scope" in cname:
        return _truncate_str("agents:run,runs:read", char_limit)

    if "action" in cname or "event" in cname:
        return _truncate_str(_EVENT_ACTIONS[(row_index - 1) % len(_EVENT_ACTIONS)], char_limit)

    if cname in ("ip", "ip_address", "client_ip"):
        # RFC 5737 documentation TEST-NET-2 block (never private LAN IPs)
        octet = ((row_index - 1) % 250) + 1
        return _truncate_str(f"198.51.100.{octet}", char_limit)

    if "url" in cname or "uri" in cname:
        return _truncate_str(f"https://{domain}/items/{row_index}", char_limit)

    if cname.endswith("_at"):
        day = ((row_index - 1) % 28) + 1
        return _truncate_str(f"2026-02-{day:02d}T12:00:00Z", char_limit)

    if col.primary_key or cname == "id":
        return _truncate_str(f"{table.name[:4]}_{row_index:04d}", char_limit)

    return _truncate_str(f"{col.name}_{row_index}", char_limit)


def generate_seed_rows(
    schema: SchemaGraph,
    *,
    rows_per_table: int = 5,
    seed: int = 42,
) -> list[tuple[TableDef, list[dict[str, Any]]]]:
    """Synthesize topologically sorted, FK-consistent rows for all tables in SchemaGraph."""
    count = max(1, rows_per_table)
    rng = random.Random(seed)
    ordered_tables, _ = topological_sort_tables(schema)
    generated_by_table: dict[str, list[dict[str, Any]]] = {}
    results: list[tuple[TableDef, list[dict[str, Any]]]] = []

    for tbl in ordered_tables:
        t_key = tbl.display_name.lower()
        table_rows: list[dict[str, Any]] = []

        for r_idx in range(1, count + 1):
            row: dict[str, Any] = {}
            fk_assigned_cols: set[str] = set()

            # Step 1: Satisfy Foreign Keys from already-generated parent rows
            for fk in tbl.foreign_keys:
                target = schema.find_table(fk.ref_table, fk.ref_schema)
                target_key = target.display_name.lower() if target is not None else fk.ref_table.lower()

                if target_key == t_key:
                    # Self-referencing FK: first row uses NULL if nullable, later rows link to prior rows
                    if table_rows:
                        parent_row = table_rows[rng.randrange(len(table_rows))]
                        for src_c, ref_c in zip(fk.columns, fk.ref_columns, strict=False):
                            ref_match = next(
                                (v for k, v in parent_row.items() if k.lower() == ref_c.lower()),
                                None,
                            )
                            row[src_c] = ref_match
                            fk_assigned_cols.add(src_c.lower())
                    else:
                        for src_c in fk.columns:
                            col_meta = tbl.get_column(src_c)
                            if col_meta is None or col_meta.nullable:
                                row[src_c] = None
                                fk_assigned_cols.add(src_c.lower())
                    continue

                parent_pool = generated_by_table.get(target_key, [])
                if parent_pool:
                    # Rotate deterministically across parent pool so every parent gets coverage
                    is_unique_fk = len(fk.columns) == 1 and bool(
                        (c_obj := tbl.get_column(fk.columns[0])) and (c_obj.unique or c_obj.primary_key)
                    )
                    if is_unique_fk:
                        parent_row = parent_pool[(r_idx - 1) % len(parent_pool)]
                    else:
                        pick_idx = ((r_idx - 1) + rng.randint(0, len(parent_pool) - 1)) % len(parent_pool)
                        parent_row = parent_pool[pick_idx]

                    for src_c, ref_c in zip(fk.columns, fk.ref_columns, strict=False):
                        if src_c.lower() in fk_assigned_cols:
                            continue
                        ref_val = next(
                            (v for k, v in parent_row.items() if k.lower() == ref_c.lower()),
                            None,
                        )
                        if ref_val is not None:
                            row[src_c] = ref_val
                            fk_assigned_cols.add(src_c.lower())
                else:
                    # Cyclic forward reference where target has not been seeded yet
                    for src_c in fk.columns:
                        col_meta = tbl.get_column(src_c)
                        if col_meta is not None and col_meta.nullable:
                            row[src_c] = None
                            fk_assigned_cols.add(src_c.lower())

            # Step 2: Populate remaining columns deterministically
            for col in tbl.columns:
                if col.name.lower() in fk_assigned_cols:
                    continue
                if col.nullable and not col.primary_key and not col.unique and col.name.lower().startswith("expires_"):
                    row[col.name] = None if (r_idx % 2 == 0) else _synthesize_scalar(tbl, col, r_idx, rng)
                else:
                    row[col.name] = _synthesize_scalar(tbl, col, r_idx, rng)

            table_rows.append(row)

        generated_by_table[t_key] = table_rows
        results.append((tbl, table_rows))

    return results


def _format_sql_literal(value: Any, dialect: str) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        if dialect == "sqlite":
            return "1" if value else "0"
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return str(value)
    s = str(value).replace("'", "''")
    return f"'{s}'"


def _quote_sql_ident(name: str, dialect: str) -> str:
    if re.match(r"^[a-z_][a-z0-9_]*$", name):
        return name
    if dialect == "mysql":
        return "`" + name.replace("`", "``") + "`"
    return '"' + name.replace('"', '""') + '"'


def _quote_qualified_table(tbl: TableDef, dialect: str) -> str:
    if tbl.schema and tbl.schema.lower() not in ("public", "main", "dbo"):
        return f"{_quote_sql_ident(tbl.schema, dialect)}.{_quote_sql_ident(tbl.name, dialect)}"
    return _quote_sql_ident(tbl.name, dialect)


def generate_seed_sql(
    schema: SchemaGraph,
    *,
    rows_per_table: int = 5,
    seed: int = 42,
) -> str:
    """Generate a deterministic, FK-ordered transactional SQL INSERT script."""
    batches = generate_seed_rows(schema, rows_per_table=rows_per_table, seed=seed)
    lines: list[str] = [
        f"-- Generated by ddlcanvas seed_synth (source={schema.source_name}, dialect={schema.dialect}, seed={seed})",
        "BEGIN;",
        "",
    ]

    for tbl, rows in batches:
        if not tbl.columns or not rows:
            continue
        col_names = [c.name for c in tbl.columns]
        quoted_cols = ", ".join(_quote_sql_ident(c, schema.dialect) for c in col_names)
        quoted_tbl = _quote_qualified_table(tbl, schema.dialect)
        lines.append(f"-- Table: {tbl.display_name} ({len(rows)} rows)")
        for row in rows:
            vals = ", ".join(_format_sql_literal(row.get(c), schema.dialect) for c in col_names)
            lines.append(f"INSERT INTO {quoted_tbl} ({quoted_cols}) VALUES ({vals});")
        lines.append("")

    lines.append("COMMIT;")
    return "\n".join(lines)


def generate_seed_jsonl(
    schema: SchemaGraph,
    *,
    rows_per_table: int = 5,
    seed: int = 42,
) -> str:
    """Generate deterministic, topologically ordered JSONL seed records."""
    batches = generate_seed_rows(schema, rows_per_table=rows_per_table, seed=seed)
    records: list[str] = []
    for tbl, rows in batches:
        for row in rows:
            payload = {
                "_table": tbl.display_name,
                "row": {c.name: row.get(c.name) for c in tbl.columns},
            }
            records.append(json.dumps(payload, ensure_ascii=False))
    return "\n".join(records)
