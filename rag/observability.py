import json
import sqlite3
from typing import Optional

DEFAULT_DB_PATH = "data/observability.db"

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS ask_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    question TEXT NOT NULL,
    retrieved_chunks TEXT NOT NULL,
    sources TEXT,
    best_distance REAL,
    gate_fired INTEGER NOT NULL,
    answer TEXT,
    degraded INTEGER NOT NULL,
    latency_ms INTEGER NOT NULL
)
"""


# Columns added after the first release. CREATE TABLE IF NOT EXISTS will not
# add them to a database created earlier (e.g. the one already on the live
# server), so _connect adds any that are missing. All nullable, so existing
# rows stay valid and the ALTER is non-destructive.
_MIGRATION_COLUMNS = (
    ("structured_status", "TEXT"),
    ("retry_count", "INTEGER"),
    ("failure_kinds", "TEXT"),
)


def _connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.execute(_CREATE_TABLE_SQL)
    existing = {row[1] for row in conn.execute("PRAGMA table_info(ask_log)")}
    for name, sql_type in _MIGRATION_COLUMNS:
        if name not in existing:
            try:
                conn.execute(f"ALTER TABLE ask_log ADD COLUMN {name} {sql_type}")
            except sqlite3.OperationalError as e:
                # Another connection added it between our PRAGMA and ALTER
                # (e.g. right after a deploy); that's the outcome we wanted.
                if "duplicate column" not in str(e).lower():
                    raise
    return conn


def log_ask(
    timestamp: str,
    question: str,
    retrieved_chunks: list,
    sources: list,
    best_distance: Optional[float],
    gate_fired: bool,
    answer: str,
    degraded: bool,
    latency_ms: int,
    db_path: str = DEFAULT_DB_PATH,
    *,
    structured_status: Optional[str] = None,
    retry_count: Optional[int] = None,
    failure_kinds: Optional[list] = None,
) -> None:
    # The structured_* fields are keyword-only on purpose: tests/conftest.py
    # patches log_ask.__defaults__ with a 1-tuple to redirect db_path, and
    # keyword-only defaults live in __kwdefaults__, so they don't disturb it.
    conn = _connect(db_path)
    try:
        conn.execute(
            """
            INSERT INTO ask_log
                (timestamp, question, retrieved_chunks, sources, best_distance, gate_fired, answer, degraded,
                 latency_ms, structured_status, retry_count, failure_kinds)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                timestamp,
                question,
                json.dumps(retrieved_chunks),
                json.dumps(sources),
                best_distance,
                int(gate_fired),
                answer,
                int(degraded),
                latency_ms,
                structured_status,
                retry_count,
                json.dumps(failure_kinds) if failure_kinds is not None else None,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def prune_old_logs(cutoff_timestamp: str, db_path: str = DEFAULT_DB_PATH) -> int:
    """Delete ask_log rows older than cutoff_timestamp (an ISO8601 string,
    comparable lexicographically since log_ask always writes
    datetime.now(timezone.utc).isoformat()). Returns the number of rows
    deleted, for the caller to report."""
    conn = _connect(db_path)
    try:
        cursor = conn.execute("DELETE FROM ask_log WHERE timestamp < ?", (cutoff_timestamp,))
        conn.commit()
        return cursor.rowcount
    finally:
        conn.close()


def get_log_summary(db_path: str = DEFAULT_DB_PATH) -> dict:
    """Aggregate stats over every logged /ask call, for the /stats-summary
    admin command. avg_latency_ms is 0.0 (not None) when the table is
    empty, so callers don't need a None-check before formatting it."""
    conn = _connect(db_path)
    try:
        cursor = conn.execute(
            "SELECT COUNT(*), SUM(gate_fired), SUM(degraded), AVG(latency_ms) FROM ask_log"
        )
        total, gate_fired_count, degraded_count, avg_latency_ms = cursor.fetchone()
        return {
            "total_asks": total or 0,
            "gate_fired_count": gate_fired_count or 0,
            "degraded_count": degraded_count or 0,
            "avg_latency_ms": avg_latency_ms if avg_latency_ms is not None else 0.0,
        }
    finally:
        conn.close()


def get_last_ask_log(db_path: str = DEFAULT_DB_PATH) -> Optional[dict]:
    conn = _connect(db_path)
    try:
        cursor = conn.execute(
            "SELECT timestamp, question, retrieved_chunks, sources, best_distance, "
            "gate_fired, answer, degraded, latency_ms, structured_status, retry_count, failure_kinds "
            "FROM ask_log ORDER BY id DESC LIMIT 1"
        )
        row = cursor.fetchone()
        if row is None:
            return None
        return {
            "timestamp": row[0],
            "question": row[1],
            "retrieved_chunks": json.loads(row[2]),
            "sources": json.loads(row[3]) if row[3] is not None else [],
            "best_distance": row[4],
            "gate_fired": bool(row[5]),
            "answer": row[6],
            "degraded": bool(row[7]),
            "latency_ms": row[8],
            "structured_status": row[9],
            "retry_count": row[10],
            "failure_kinds": json.loads(row[11]) if row[11] else [],
        }
    finally:
        conn.close()
