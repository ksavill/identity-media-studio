"""PostgreSQL query, table, and index monitoring without exposing query text."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa

_QUERY_LIMIT = 20
_LARGE_UNUSED_INDEX_BYTES = 50 * 1024 * 1024


def _issues(
    tables: list[dict[str, Any]],
    indexes: list[dict[str, Any]],
    *,
    query_monitoring_available: bool,
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    if not query_monitoring_available:
        issues.append(
            {
                "code": "query_monitoring_unavailable",
                "severity": "warning",
                "subject": "pg_stat_statements",
                "summary": "Query fingerprint timing is unavailable.",
                "remediation": (
                    "Enable pg_stat_statements in shared_preload_libraries and create "
                    "the extension in the Studio database."
                ),
            }
        )
    for table in tables:
        if table["dead_rows"] >= 1000 and table["dead_tuple_ratio"] >= 0.20:
            issues.append(
                {
                    "code": "table_dead_tuple_pressure",
                    "severity": "warning",
                    "subject": table["table"],
                    "summary": "Estimated dead tuples exceed 20% of table rows.",
                    "remediation": (
                        "Inspect autovacuum settings and long-running transactions "
                        "before scheduling a manual VACUUM."
                    ),
                }
            )
        if table["sequential_scans"] >= 100 and table["sequential_scans"] > (
            table["index_scans"] * 2
        ):
            issues.append(
                {
                    "code": "sequential_scan_hotspot",
                    "severity": "warning",
                    "subject": table["table"],
                    "summary": "Sequential scans materially exceed index scans.",
                    "remediation": (
                        "Inspect normalized top-query fingerprints with EXPLAIN in a "
                        "safe environment before adding or changing an index."
                    ),
                }
            )
    for index in indexes:
        if not index["valid"] or not index["ready"]:
            issues.append(
                {
                    "code": "invalid_index",
                    "severity": "critical",
                    "subject": index["index"],
                    "summary": "PostgreSQL reports the index as invalid or not ready.",
                    "remediation": (
                        "Investigate the failed build and use a reviewed concurrent "
                        "reindex or migration; do not drop it automatically."
                    ),
                }
            )
        elif (
            not index["unique"]
            and index["scans"] == 0
            and index["size_bytes"] >= _LARGE_UNUSED_INDEX_BYTES
        ):
            issues.append(
                {
                    "code": "large_unscanned_index",
                    "severity": "warning",
                    "subject": index["index"],
                    "summary": "A large non-unique index has no scans since statistics reset.",
                    "remediation": (
                        "Confirm a representative statistics window and migration/constraint "
                        "usage before considering removal."
                    ),
                }
            )
    return issues


async def collect_database_report(application) -> dict[str, Any]:
    """Read bounded PostgreSQL statistics; never return normalized or raw SQL text."""
    async with application.state.session_factory() as session:
        stats_reset = await session.scalar(
            sa.text(
                "SELECT stats_reset FROM pg_stat_database "
                "WHERE datname = current_database()"
            )
        )
        table_rows = (
            await session.execute(
                sa.text(
                    """
                    SELECT
                        relname AS table_name,
                        COALESCE(seq_scan, 0) AS sequential_scans,
                        COALESCE(idx_scan, 0) AS index_scans,
                        COALESCE(n_live_tup, 0) AS live_rows,
                        COALESCE(n_dead_tup, 0) AS dead_rows,
                        last_vacuum,
                        last_autovacuum,
                        last_analyze,
                        last_autoanalyze
                    FROM pg_stat_user_tables
                    WHERE schemaname = current_schema()
                    ORDER BY relname
                    """
                )
            )
        ).mappings()
        tables = []
        for row in table_rows:
            live = int(row["live_rows"])
            dead = int(row["dead_rows"])
            total = live + dead
            tables.append(
                {
                    "table": row["table_name"],
                    "sequential_scans": int(row["sequential_scans"]),
                    "index_scans": int(row["index_scans"]),
                    "live_rows": live,
                    "dead_rows": dead,
                    "dead_tuple_ratio": round(dead / total, 6) if total else 0.0,
                    "last_vacuum_at": row["last_vacuum"],
                    "last_autovacuum_at": row["last_autovacuum"],
                    "last_analyze_at": row["last_analyze"],
                    "last_autoanalyze_at": row["last_autoanalyze"],
                }
            )
        index_rows = (
            await session.execute(
                sa.text(
                    """
                    SELECT
                        stats.relname AS table_name,
                        stats.indexrelname AS index_name,
                        COALESCE(stats.idx_scan, 0) AS scans,
                        COALESCE(stats.idx_tup_read, 0) AS tuples_read,
                        COALESCE(stats.idx_tup_fetch, 0) AS tuples_fetched,
                        pg_relation_size(stats.indexrelid) AS size_bytes,
                        definition.indisunique AS is_unique,
                        definition.indisvalid AS is_valid,
                        definition.indisready AS is_ready
                    FROM pg_stat_user_indexes AS stats
                    JOIN pg_index AS definition
                      ON definition.indexrelid = stats.indexrelid
                    WHERE stats.schemaname = current_schema()
                    ORDER BY stats.relname, stats.indexrelname
                    """
                )
            )
        ).mappings()
        indexes = [
            {
                "table": row["table_name"],
                "index": row["index_name"],
                "scans": int(row["scans"]),
                "tuples_read": int(row["tuples_read"]),
                "tuples_fetched": int(row["tuples_fetched"]),
                "size_bytes": int(row["size_bytes"]),
                "unique": bool(row["is_unique"]),
                "valid": bool(row["is_valid"]),
                "ready": bool(row["is_ready"]),
            }
            for row in index_rows
        ]
        query_monitoring_available = bool(
            await session.scalar(
                sa.text(
                    """
                    SELECT
                        EXISTS (
                            SELECT 1
                            FROM pg_extension
                            WHERE extname = 'pg_stat_statements'
                        )
                        AND 'pg_stat_statements' = ANY (
                            regexp_split_to_array(
                                current_setting('shared_preload_libraries'),
                                '\\s*,\\s*'
                            )
                        )
                    """
                )
            )
        )
        queries: list[dict[str, Any]] = []
        if query_monitoring_available:
            query_rows = (
                await session.execute(
                    sa.text(
                        """
                        SELECT
                            queryid::text AS query_id,
                            calls,
                            total_exec_time / 1000.0 AS total_exec_seconds,
                            mean_exec_time AS mean_exec_ms,
                            rows,
                            shared_blks_hit,
                            shared_blks_read,
                            temp_blks_written
                        FROM pg_stat_statements
                        WHERE dbid = (
                            SELECT oid FROM pg_database WHERE datname = current_database()
                        )
                        ORDER BY total_exec_time DESC
                        LIMIT :limit
                        """
                    ),
                    {"limit": _QUERY_LIMIT},
                )
            ).mappings()
            queries = [
                {
                    "query_id": row["query_id"],
                    "calls": int(row["calls"]),
                    "total_exec_seconds": round(float(row["total_exec_seconds"]), 6),
                    "mean_exec_ms": round(float(row["mean_exec_ms"]), 6),
                    "rows": int(row["rows"]),
                    "shared_blocks_hit": int(row["shared_blks_hit"]),
                    "shared_blocks_read": int(row["shared_blks_read"]),
                    "temp_blocks_written": int(row["temp_blks_written"]),
                }
                for row in query_rows
            ]
    return {
        "generated_at": datetime.now(UTC),
        "statistics_reset_at": stats_reset,
        "query_monitoring_available": query_monitoring_available,
        "query_limit": _QUERY_LIMIT,
        "tables": tables,
        "indexes": indexes,
        "queries": queries,
        "issues": _issues(
            tables,
            indexes,
            query_monitoring_available=query_monitoring_available,
        ),
    }


class DatabaseMonitoringCache:
    """Short-lived process cache for PostgreSQL statistics and metrics scrapes."""

    def __init__(self, ttl_seconds: float = 60.0):
        self.ttl_seconds = ttl_seconds
        self._expires_at = 0.0
        self._value: dict[str, Any] | None = None
        self._lock = asyncio.Lock()

    async def get(self, application, *, refresh: bool = False) -> dict[str, Any]:
        if not refresh and self._value is not None and time.monotonic() < self._expires_at:
            return self._value
        async with self._lock:
            if not refresh and self._value is not None and time.monotonic() < self._expires_at:
                return self._value
            self._value = await collect_database_report(application)
            self._expires_at = time.monotonic() + self.ttl_seconds
            return self._value
