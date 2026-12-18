"""Schema Doctor — 8 database architecture, integrity, and performance lint rules (DDL001–DDL008)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Any

from ddlcanvas.ddl_parser import SchemaGraph, TableDef


class Severity(str, Enum):
    """Severity levels for Schema Doctor findings."""

    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"

    @property
    def rank(self) -> int:
        return _SEVERITY_RANK[self]


_SEVERITY_RANK: dict[Severity, int] = {
    Severity.CRITICAL: 4,
    Severity.HIGH: 3,
    Severity.MEDIUM: 2,
    Severity.LOW: 1,
}

_SEVERITY_PENALTY: dict[Severity, int] = {
    Severity.CRITICAL: 25,
    Severity.HIGH: 10,
    Severity.MEDIUM: 6,
    Severity.LOW: 3,
}

_FLOAT_TYPES = frozenset(
    {
        "FLOAT",
        "FLOAT4",
        "FLOAT8",
        "REAL",
        "DOUBLE",
        "DOUBLE PRECISION",
    }
)

_MONETARY_TOKENS = frozenset(
    {
        "price",
        "amount",
        "balance",
        "cost",
        "fee",
        "subtotal",
        "tax",
        "revenue",
        "salary",
        "payout",
    }
)

_RAW_PASSWORD_NAMES = frozenset(
    {
        "password",
        "passwd",
        "user_password",
        "raw_password",
        "plain_password",
        "plaintext_password",
    }
)


@dataclass(frozen=True)
class DoctorFinding:
    """Single actionable lint finding produced by Schema Doctor."""

    rule_id: str
    severity: Severity
    table: str
    column: str | None
    title: str
    message: str
    fix_sql: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "severity": self.severity.value,
            "table": self.table,
            "column": self.column,
            "title": self.title,
            "message": self.message,
            "fix_sql": self.fix_sql,
        }


@dataclass
class AuditReport:
    """Aggregated Schema Doctor health report."""

    source_name: str
    dialect: str
    table_count: int
    relationship_count: int
    score: int
    grade: str
    findings: list[DoctorFinding]

    @property
    def fix_sql(self) -> str:
        seen: set[str] = set()
        statements: list[str] = []
        for finding in self.findings:
            if finding.fix_sql and finding.fix_sql not in seen:
                seen.add(finding.fix_sql)
                statements.append(finding.fix_sql)
        return "\n".join(statements)

    def should_fail(self, fail_on: str) -> bool:
        threshold_key = fail_on.strip().upper()
        if threshold_key in ("", "NONE"):
            return False
        try:
            threshold = Severity(threshold_key)
        except ValueError:
            return False
        return any(f.severity.rank >= threshold.rank for f in self.findings)

    def to_dict(self) -> dict[str, Any]:
        counts = {sev.value: 0 for sev in Severity}
        for f in self.findings:
            counts[f.severity.value] += 1
        return {
            "source_name": self.source_name,
            "dialect": self.dialect,
            "table_count": self.table_count,
            "relationship_count": self.relationship_count,
            "score": self.score,
            "grade": self.grade,
            "counts": counts,
            "findings": [f.to_dict() for f in self.findings],
            "fix_sql": self.fix_sql,
        }

    def format_text(self) -> str:
        lines: list[str] = [
            f"ddlcanvas Schema Doctor — {self.source_name} ({self.dialect})",
            f"Tables: {self.table_count} | Foreign Keys: {self.relationship_count} | "
            f"Health Score: {self.score}/100 ({self.grade})",
            "-" * 74,
        ]
        if not self.findings:
            lines.append("No architectural or performance issues detected (0 findings).")
            return "\n".join(lines)

        for f in self.findings:
            target = f"{f.table}.{f.column}" if f.column else f.table
            lines.append(f"[{f.severity.value}] {f.rule_id} ({target}): {f.title}")
            lines.append(f"  Why: {f.message}")
            if f.fix_sql:
                lines.append(f"  Fix: {f.fix_sql}")
        return "\n".join(lines)


def _compute_grade(score: int) -> str:
    if score >= 95:
        return "A+"
    if score >= 88:
        return "A"
    if score >= 78:
        return "B"
    if score >= 65:
        return "C"
    if score >= 50:
        return "D"
    return "F"


def _is_monetary_column(col_name: str) -> bool:
    lower = col_name.lower()
    if lower in _MONETARY_TOKENS:
        return True
    parts = [p for p in re.split(r"[^a-z0-9]+", lower) if p]
    return any(part in _MONETARY_TOKENS for part in parts)


def _canonical_type_family(base_type: str, dialect: str) -> str:
    upper = base_type.upper().strip()
    if upper in ("SMALLINT", "SMALLSERIAL", "INT2", "TINYINT"):
        return "int64" if dialect == "sqlite" else "int16"
    if upper in ("INT", "INTEGER", "INT4", "SERIAL", "MEDIUMINT"):
        return "int64" if dialect == "sqlite" else "int32"
    if upper in ("BIGINT", "BIGSERIAL", "INT8"):
        return "int64"
    if upper == "UUID":
        return "uuid"
    if upper in ("VARCHAR", "CHAR", "TEXT", "CHARACTER VARYING", "CHAR VARYING", "NVARCHAR"):
        return "text"
    if upper in ("NUMERIC", "DECIMAL"):
        return "numeric"
    if upper in _FLOAT_TYPES:
        return "float"
    return "unknown"


def _check_unindexed_fks_and_integrity(
    schema: SchemaGraph,
    table: TableDef,
    findings: list[DoctorFinding],
) -> None:
    """Check DDL001 (unindexed FK), DDL003 (broken FK target), and DDL007 (FK ID type mismatch)."""
    indexed_prefixes: list[tuple[str, ...]] = [
        tuple(c.lower() for c in idx.columns) for idx in table.indexes if idx.columns
    ]

    for fk in table.foreign_keys:
        fk_cols_lower = tuple(c.lower() for c in fk.columns)
        col_label = ", ".join(fk.columns)

        # DDL003: Broken Foreign Key referencing nonexistent target table or column
        target_tbl = schema.find_table(fk.ref_table, fk.ref_schema)
        target_valid = True
        if target_tbl is None:
            target_valid = False
            findings.append(
                DoctorFinding(
                    rule_id="DDL003",
                    severity=Severity.CRITICAL,
                    table=table.display_name,
                    column=col_label,
                    title="Broken Foreign Key Target Table",
                    message=(
                        f"Foreign key ({col_label}) references table '{fk.ref_table}', "
                        "which does not exist in the schema."
                    ),
                )
            )
        else:
            if len(fk.columns) != len(fk.ref_columns):
                target_valid = False
                findings.append(
                    DoctorFinding(
                        rule_id="DDL003",
                        severity=Severity.CRITICAL,
                        table=table.display_name,
                        column=col_label,
                        title="Foreign Key Column Arity Mismatch",
                        message=(
                            f"Foreign key ({col_label}) has {len(fk.columns)} column(s) but references "
                            f"{len(fk.ref_columns)} column(s) on '{target_tbl.display_name}'."
                        ),
                    )
                )
            else:
                for ref_col_name in fk.ref_columns:
                    if target_tbl.get_column(ref_col_name) is None:
                        target_valid = False
                        findings.append(
                            DoctorFinding(
                                rule_id="DDL003",
                                severity=Severity.CRITICAL,
                                table=table.display_name,
                                column=col_label,
                                title="Broken Foreign Key Target Column",
                                message=(
                                    f"Foreign key ({col_label}) references nonexistent column "
                                    f"'{target_tbl.display_name}.{ref_col_name}'."
                                ),
                            )
                        )

        # DDL001: Unindexed Foreign Key Column
        is_covered = any(
            len(idx_cols) >= len(fk_cols_lower) and idx_cols[: len(fk_cols_lower)] == fk_cols_lower
            for idx_cols in indexed_prefixes
        )
        if not is_covered:
            safe_tbl = re.sub(r"[^A-Za-z0-9_]", "_", table.name)
            safe_cols = "_".join(re.sub(r"[^A-Za-z0-9_]", "_", c) for c in fk.columns)
            idx_name = f"idx_{safe_tbl}_{safe_cols}"
            findings.append(
                DoctorFinding(
                    rule_id="DDL001",
                    severity=Severity.HIGH,
                    table=table.display_name,
                    column=col_label,
                    title="Unindexed Foreign Key Column",
                    message=(
                        f"Foreign key ({col_label})->'{fk.ref_table}' has no covering left-prefix index, "
                        "causing full-table scans on parent DELETE/UPDATE locks and slow JOINs."
                    ),
                    fix_sql=f"CREATE INDEX {idx_name} ON {table.display_name} ({col_label});",
                )
            )

        # DDL007 (sub-check): Inconsistent ID type mismatch across FK boundary
        if target_valid and target_tbl is not None:
            for src_c_name, ref_c_name in zip(fk.columns, fk.ref_columns, strict=True):
                src_col = table.get_column(src_c_name)
                ref_col = target_tbl.get_column(ref_c_name)
                if src_col is None or ref_col is None:
                    continue
                src_fam = _canonical_type_family(src_col.base_type, schema.dialect)
                ref_fam = _canonical_type_family(ref_col.base_type, schema.dialect)
                if src_fam != "unknown" and ref_fam != "unknown" and src_fam != ref_fam:
                    target_type = "BIGINT" if ref_col.base_type == "BIGSERIAL" else ref_col.raw_type
                    if ref_col.base_type == "SERIAL":
                        target_type = "INT"
                    findings.append(
                        DoctorFinding(
                            rule_id="DDL007",
                            severity=Severity.LOW,
                            table=table.display_name,
                            column=src_col.name,
                            title="Cross-FK Column Type Mismatch",
                            message=(
                                f"Column '{table.display_name}.{src_col.name}' ({src_col.raw_type}) "
                                f"mismatches referenced '{target_tbl.display_name}.{ref_col.name}' "
                                f"({ref_col.raw_type}), risking overflow or index-cast penalties."
                            ),
                            fix_sql=(
                                f"ALTER TABLE {table.display_name} "
                                f"ALTER COLUMN {src_col.name} TYPE {target_type};"
                            ),
                        )
                    )


def _check_cycles_and_cascades(schema: SchemaGraph, findings: list[DoctorFinding]) -> None:
    """Check DDL005: Circular FK dependency cycles and ON DELETE CASCADE chains of depth >= 3."""
    table_map: dict[str, TableDef] = {t.display_name.lower(): t for t in schema.tables}
    adj: dict[str, list[str]] = {key: [] for key in table_map}
    cascade_children: dict[str, list[str]] = {key: [] for key in table_map}

    for tbl in schema.tables:
        src_key = tbl.display_name.lower()
        for fk in tbl.foreign_keys:
            target = schema.find_table(fk.ref_table, fk.ref_schema)
            if target is None:
                continue
            dst_key = target.display_name.lower()
            if src_key == dst_key:
                # Non-nullable self-reference cannot be inserted without deferred constraints
                all_non_null = all(
                    (c := tbl.get_column(col_name)) is not None and not c.nullable
                    for col_name in fk.columns
                )
                if all_non_null:
                    findings.append(
                        DoctorFinding(
                            rule_id="DDL005",
                            severity=Severity.MEDIUM,
                            table=tbl.display_name,
                            column=", ".join(fk.columns),
                            title="Non-Nullable Self-Referencing Foreign Key Cycle",
                            message=(
                                f"Table '{tbl.display_name}' has a NOT NULL self-referencing FK "
                                f"({', '.join(fk.columns)}), preventing root row insertion."
                            ),
                        )
                    )
                continue

            if dst_key not in adj[src_key]:
                adj[src_key].append(dst_key)
            if fk.on_delete == "CASCADE" and src_key not in cascade_children[dst_key]:
                cascade_children[dst_key].append(src_key)

    # Detect multi-table elementary cycles deterministically
    ordered_keys = list(table_map.keys())
    key_index = {k: idx for idx, k in enumerate(ordered_keys)}
    seen_cycles: set[tuple[str, ...]] = set()

    def _dfs_cycles(start_k: str, curr_k: str, path: list[str], visited: set[str]) -> None:
        for nxt in adj[curr_k]:
            if nxt == start_k and len(path) >= 2:
                canonical_rotations = [tuple(path[i:] + path[:i]) for i in range(len(path))]
                canonical = min(canonical_rotations)
                if canonical not in seen_cycles:
                    seen_cycles.add(canonical)
                    display_chain = " -> ".join(table_map[k].display_name for k in [*path, start_k])
                    anchor_tbl = table_map[path[0]].display_name
                    findings.append(
                        DoctorFinding(
                            rule_id="DDL005",
                            severity=Severity.MEDIUM,
                            table=anchor_tbl,
                            column=None,
                            title="Circular Foreign-Key Dependency Cycle",
                            message=(
                                f"Circular foreign-key dependency detected ({display_chain}), "
                                "complicating migrations, topological seeding, and deletions."
                            ),
                        )
                    )
            elif key_index[nxt] > key_index[start_k] and nxt not in visited:
                visited.add(nxt)
                path.append(nxt)
                _dfs_cycles(start_k, nxt, path, visited)
                path.pop()
                visited.remove(nxt)

    for k in ordered_keys:
        _dfs_cycles(k, k, [k], {k})

    # Detect ON DELETE CASCADE chains of depth >= 3 (4+ tables: T0 -> T1 -> T2 -> T3)
    maximal_cascade_paths: list[tuple[str, ...]] = []

    def _dfs_cascade(curr_k: str, path: list[str]) -> None:
        extended = False
        for child_k in cascade_children[curr_k]:
            if child_k not in path:
                extended = True
                path.append(child_k)
                _dfs_cascade(child_k, path)
                path.pop()
        if not extended and len(path) >= 4:
            maximal_cascade_paths.append(tuple(path))

    for root_k in ordered_keys:
        _dfs_cascade(root_k, [root_k])

    # Keep only paths that are not strict suffixes/sub-slices of a longer reported cascade path
    filtered_cascades: list[tuple[str, ...]] = []
    for candidate in sorted(maximal_cascade_paths, key=len, reverse=True):
        cand_str = "|".join(candidate)
        if not any(cand_str in "|".join(existing) for existing in filtered_cascades):
            filtered_cascades.append(candidate)

    for chain in filtered_cascades:
        depth = len(chain) - 1
        chain_label = " -> ".join(table_map[k].display_name for k in chain)
        root_display = table_map[chain[0]].display_name
        findings.append(
            DoctorFinding(
                rule_id="DDL005",
                severity=Severity.MEDIUM,
                table=root_display,
                column=None,
                title=f"Deep ON DELETE CASCADE Chain (Depth {depth})",
                message=(
                    f"Deleting a row in '{root_display}' cascades across {depth} hops ({chain_label}), "
                    "risking accidental bulk data loss and long lock contention."
                ),
            )
        )


def _check_redundant_indexes(table: TableDef, findings: list[DoctorFinding]) -> None:
    """Check DDL006: Explicit index A is a duplicate or strict left-prefix of index B on the same table."""
    for i, idx_a in enumerate(table.indexes):
        if idx_a.implicit or not idx_a.columns:
            continue
        cols_a = tuple(c.lower() for c in idx_a.columns)
        covering_name: str | None = None

        for j, idx_b in enumerate(table.indexes):
            if i == j or not idx_b.columns:
                continue
            cols_b = tuple(c.lower() for c in idx_b.columns)

            # Case 1: Strict left-prefix (A is non-unique and shorter than B)
            if not idx_a.unique and len(cols_a) < len(cols_b) and cols_b[: len(cols_a)] == cols_a:
                covering_name = idx_b.name
                break

            # Case 2: Exact same column list
            if (
                cols_a == cols_b
                and (not idx_a.unique or idx_b.unique)
                and (idx_b.implicit or j < i)
            ):
                covering_name = idx_b.name
                break

        if covering_name is not None:
            findings.append(
                DoctorFinding(
                    rule_id="DDL006",
                    severity=Severity.MEDIUM,
                    table=table.display_name,
                    column=", ".join(idx_a.columns),
                    title="Redundant Left-Prefix or Duplicate Index",
                    message=(
                        f"Index '{idx_a.name}' on ({', '.join(idx_a.columns)}) is already covered "
                        f"by '{covering_name}', wasting write IOPS and buffer pool memory."
                    ),
                    fix_sql=f"DROP INDEX {idx_a.name};",
                )
            )


def audit_schema(
    schema: SchemaGraph,
    *,
    ignore_rules: Sequence[str] = (),
) -> AuditReport:
    """Run all 8 Schema Doctor rules (DDL001–DDL008) against a parsed SchemaGraph."""
    ignored = {r.strip().upper() for r in ignore_rules if r.strip()}
    raw_findings: list[DoctorFinding] = []

    for table in schema.tables:
        # DDL002: Missing PRIMARY KEY
        if not table.primary_key:
            has_id = table.get_column("id") is not None
            fix = (
                f"ALTER TABLE {table.display_name} ADD PRIMARY KEY (id);"
                if has_id
                else f"ALTER TABLE {table.display_name} ADD COLUMN id BIGINT PRIMARY KEY;"
            )
            raw_findings.append(
                DoctorFinding(
                    rule_id="DDL002",
                    severity=Severity.HIGH,
                    table=table.display_name,
                    column=None,
                    title="Table Missing PRIMARY KEY",
                    message=(
                        f"Table '{table.display_name}' lacks a PRIMARY KEY, breaking row identity, "
                        "logical replication, and clustered index locality."
                    ),
                    fix_sql=fix,
                )
            )

        # DDL001, DDL003, and DDL007 (cross-FK type mismatch)
        _check_unindexed_fks_and_integrity(schema, table, raw_findings)

        # DDL006: Redundant duplicate / left-prefix index
        _check_redundant_indexes(table, raw_findings)

        # DDL007: Wide table (>35 columns)
        if len(table.columns) > 35:
            raw_findings.append(
                DoctorFinding(
                    rule_id="DDL007",
                    severity=Severity.LOW,
                    table=table.display_name,
                    column=None,
                    title=f"Wide Table ({len(table.columns)} Columns)",
                    message=(
                        f"Table '{table.display_name}' defines {len(table.columns)} columns (>35), "
                        "increasing tuple width and I/O amplification; consider vertical partitioning."
                    ),
                )
            )

        # Per-column rules: DDL004 & DDL008
        for col in table.columns:
            # DDL004: Floating-point currency/monetary column
            if col.base_type in _FLOAT_TYPES and _is_monetary_column(col.name):
                raw_findings.append(
                    DoctorFinding(
                        rule_id="DDL004",
                        severity=Severity.HIGH,
                        table=table.display_name,
                        column=col.name,
                        title="Floating-Point Monetary Column",
                        message=(
                            f"Monetary column '{table.display_name}.{col.name}' uses binary float "
                            f"'{col.raw_type}', causing IEEE-754 rounding errors; use NUMERIC or integer cents."
                        ),
                        fix_sql=(
                            f"ALTER TABLE {table.display_name} "
                            f"ALTER COLUMN {col.name} TYPE NUMERIC(12, 4);"
                        ),
                    )
                )

            # DDL008 (a): Naive TIMESTAMP without timezone in Postgres
            if (
                schema.dialect == "postgres" and col.base_type in ("TIMESTAMP", "TIMESTAMP WITHOUT TIME ZONE")
            ) or col.base_type == "TIMESTAMP WITHOUT TIME ZONE":
                raw_findings.append(
                    DoctorFinding(
                        rule_id="DDL008",
                        severity=Severity.LOW,
                        table=table.display_name,
                        column=col.name,
                        title="Timestamp Column Lacking Timezone Awareness",
                        message=(
                            f"Column '{table.display_name}.{col.name}' uses '{col.raw_type}' without timezone "
                            "offset; prefer TIMESTAMPTZ in PostgreSQL to store unambiguous UTC instants."
                        ),
                        fix_sql=(
                            f"ALTER TABLE {table.display_name} "
                            f"ALTER COLUMN {col.name} TYPE TIMESTAMPTZ;"
                        ),
                    )
                )

            # DDL008 (b): Raw password column name instead of password_hash
            if col.name.lower() in _RAW_PASSWORD_NAMES:
                raw_findings.append(
                    DoctorFinding(
                        rule_id="DDL008",
                        severity=Severity.LOW,
                        table=table.display_name,
                        column=col.name,
                        title="Ambiguous Raw Password Column Name",
                        message=(
                            f"Column '{table.display_name}.{col.name}' suggests raw credential storage; "
                            "store salted Argon2id/bcrypt digests in 'password_hash'."
                        ),
                        fix_sql=(
                            f"ALTER TABLE {table.display_name} "
                            f"RENAME COLUMN {col.name} TO password_hash;"
                        ),
                    )
                )

    # DDL005: Circular FK cycles & deep ON DELETE CASCADE chains
    _check_cycles_and_cascades(schema, raw_findings)

    filtered = [f for f in raw_findings if f.rule_id not in ignored]
    filtered.sort(key=lambda f: (-f.severity.rank, f.rule_id, f.table, f.column or ""))

    total_penalty = sum(_SEVERITY_PENALTY[f.severity] for f in filtered)
    score = max(0, min(100, 100 - total_penalty))
    grade = _compute_grade(score)
    rel_count = sum(len(t.foreign_keys) for t in schema.tables)

    return AuditReport(
        source_name=schema.source_name,
        dialect=schema.dialect,
        table_count=len(schema.tables),
        relationship_count=rel_count,
        score=score,
        grade=grade,
        findings=filtered,
    )
