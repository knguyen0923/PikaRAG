"""Hard monthly spend cap for paid (Bedrock) calls.

Design: reserve the *worst-case* cost of a call before making it, inside a
single BEGIN IMMEDIATE transaction (atomic check-and-insert), then settle to
the real token cost afterwards or release on failure. Because the check and
the insert are one transaction, concurrent /ask requests cannot jointly
overshoot the cap. Reservations left behind by a crash keep counting for
the month -- deliberately conservative.

db_path is Optional[str] = None and resolved against the module global at
*call* time (not baked into __defaults__), so tests/conftest.py can redirect
it with a plain monkeypatch of DEFAULT_DB_PATH.
"""
import math
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

# Anchored to the repo root (not the cwd) so every entry point shares one ledger.
DEFAULT_DB_PATH = str(Path(__file__).resolve().parent.parent / "data" / "spend.db")

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS bedrock_spend (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    month TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    purpose TEXT NOT NULL,
    model TEXT NOT NULL,
    input_tokens INTEGER,
    output_tokens INTEGER,
    cost_usd REAL NOT NULL,
    status TEXT NOT NULL
)
"""

_SUM_SQL = "SELECT COALESCE(SUM(cost_usd), 0) FROM bedrock_spend WHERE month = ?"


class SpendCapExceeded(Exception):
    """Raised *before* a paid call that could push this month's spend past the cap."""


def _now(now: Optional[datetime]) -> datetime:
    return now if now is not None else datetime.now(timezone.utc)


def _connect(db_path: Optional[str]) -> sqlite3.Connection:
    # isolation_level=None => autocommit; transactions are explicit below.
    path = db_path or DEFAULT_DB_PATH
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute(_CREATE_TABLE_SQL)
    return conn


def estimate_cost_usd(
    input_tokens: int, output_tokens: int, price_in_per_mtok: float, price_out_per_mtok: float
) -> float:
    return (input_tokens * price_in_per_mtok + output_tokens * price_out_per_mtok) / 1_000_000


def month_spend(db_path: Optional[str] = None, now: Optional[datetime] = None) -> float:
    conn = _connect(db_path)
    try:
        return float(conn.execute(_SUM_SQL, (_now(now).strftime("%Y-%m"),)).fetchone()[0])
    finally:
        conn.close()


def reserve(
    worst_case_usd: float,
    cap_usd: float,
    purpose: str,
    model: str,
    db_path: Optional[str] = None,
    now: Optional[datetime] = None,
) -> int:
    # Fail closed: NaN/inf make every comparison below meaningless (NaN > x is
    # always False, which would silently disable the cap).
    if not (math.isfinite(worst_case_usd) and math.isfinite(cap_usd)) or worst_case_usd < 0:
        raise SpendCapExceeded(f"refusing non-finite or negative cap/cost (cap={cap_usd!r}, cost={worst_case_usd!r})")
    moment = _now(now)
    month = moment.strftime("%Y-%m")
    conn = _connect(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        spent = float(conn.execute(_SUM_SQL, (month,)).fetchone()[0])
        if spent + worst_case_usd > cap_usd:
            conn.execute("ROLLBACK")
            raise SpendCapExceeded(
                f"monthly cap ${cap_usd:.2f} would be exceeded "
                f"(spent/reserved ${spent:.4f} + this call's worst case ${worst_case_usd:.4f})"
            )
        cursor = conn.execute(
            "INSERT INTO bedrock_spend (month, timestamp, purpose, model, cost_usd, status) "
            "VALUES (?, ?, ?, ?, ?, 'reserved')",
            (month, moment.isoformat(), purpose, model, worst_case_usd),
        )
        reservation_id = cursor.lastrowid
        conn.execute("COMMIT")
        return reservation_id
    finally:
        conn.close()


def settle(
    reservation_id: int, input_tokens: int, output_tokens: int, cost_usd: float, db_path: Optional[str] = None
) -> None:
    conn = _connect(db_path)
    try:
        conn.execute(
            "UPDATE bedrock_spend SET input_tokens = ?, output_tokens = ?, cost_usd = ?, status = 'settled' "
            "WHERE id = ?",
            (input_tokens, output_tokens, cost_usd, reservation_id),
        )
    finally:
        conn.close()


def release(reservation_id: int, db_path: Optional[str] = None) -> None:
    conn = _connect(db_path)
    try:
        conn.execute("UPDATE bedrock_spend SET cost_usd = 0, status = 'released' WHERE id = ?", (reservation_id,))
    finally:
        conn.close()
