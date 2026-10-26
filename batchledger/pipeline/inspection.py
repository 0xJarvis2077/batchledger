"""Read-only queue health projections without loading plans or claiming work."""

import sqlite3
import time

from batchledger.codec import parse_json
from batchledger.errors import ConflictError, IntegrityError, ValidationError
from batchledger.pipeline.retry import RetryPolicy
from batchledger.pipeline.validation import closed_shape, positive_integer, timestamp
from batchledger.storage.database import Database


def _queue_installed(connection: sqlite3.Connection) -> bool:
    installed = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='pipeline_schema'"
    ).fetchone()
    if installed is None:
        return False
    version = connection.execute(
        "SELECT version FROM pipeline_schema WHERE name='jobs'"
    ).fetchone()
    if version is None or version[0] != 1:
        raise IntegrityError("unsupported pipeline schema version")
    return True


def preview_recovery(
    database: Database, *, now: float | None = None, limit: int = 100
) -> dict:
    """Project one bounded recovery batch without installing or mutating a queue.

    The observation is a read snapshot, not a reservation: subsequent heartbeats
    and recoveries may change the batch before an operator actually recovers it.
    """
    positive_integer(limit, "limit", 1000)
    observed = timestamp(time.time() if now is None else now)
    result = {"observed_at": observed, "jobs": [], "has_more": False}
    try:
        with database.transaction(write=False) as connection:
            if not _queue_installed(connection):
                return result
            rows = connection.execute(
                """SELECT id,generation,attempts,lease_until,policy_json
                FROM pipeline_jobs WHERE state='running' AND lease_until<=?
                ORDER BY lease_until,id LIMIT ?""",
                (observed, limit + 1),
            ).fetchall()
            jobs = [_recovery_candidate(row, observed) for row in rows[:limit]]
    except sqlite3.DatabaseError as exc:
        code = getattr(exc, "sqlite_errorcode", 0) & 255
        if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise ConflictError("pipeline queue is busy; retry later") from exc
        if code in (
            sqlite3.SQLITE_CORRUPT,
            sqlite3.SQLITE_NOTADB,
            sqlite3.SQLITE_SCHEMA,
        ) or (
            code == sqlite3.SQLITE_ERROR
            and str(exc).startswith(("no such table:", "no such column:"))
        ):
            raise IntegrityError(
                "pipeline recovery storage is incomplete or damaged"
            ) from exc
        raise
    return {"observed_at": observed, "jobs": jobs, "has_more": len(rows) > limit}


def _recovery_candidate(row: sqlite3.Row, observed: float) -> dict:
    try:
        encoded = row["policy_json"]
        if not isinstance(encoded, str):
            raise ValidationError("stored retry policy must be JSON text")
        definition = parse_json(encoded)
        if not isinstance(definition, dict):
            raise ValidationError("stored retry policy must be an object")
        closed_shape(
            definition,
            {"max_attempts", "base_delay", "max_delay"},
            set(),
            "retry policy",
        )
        policy = RetryPolicy(**definition)
        next_available = policy.next_available_at(row["attempts"], now=observed)
    except ValidationError as exc:
        raise IntegrityError(
            "pipeline recovery policy or attempt state is invalid"
        ) from exc
    return {
        "id": row["id"],
        "generation": row["generation"],
        "attempts": row["attempts"],
        "max_attempts": policy.max_attempts,
        "lease_until": row["lease_until"],
        "next_state": "dead" if next_available is None else "pending",
        "available_at": observed if next_available is None else next_available,
    }


def queue_status(database: Database, *, now: float | None = None) -> dict:
    """Count the entire queue in one read snapshot, including uninstalled queues.

    Ready and expired include their deadline. Expired leases stay running until
    explicit recovery or a worker claim; inspection never performs recovery.
    """
    observed = timestamp(time.time() if now is None else now)
    states = dict.fromkeys(("pending", "running", "succeeded", "dead", "cancelled"), 0)
    result = {
        "observed_at": observed,
        "total": 0,
        "states": states,
        "pending": {
            "ready": 0,
            "delayed": 0,
            "oldest_ready_at": None,
            "next_available_at": None,
        },
        "running": {"active": 0, "expired": 0, "next_lease_expiry": None},
    }
    with database.transaction(write=False) as connection:
        if not _queue_installed(connection):
            return result
        rows = connection.execute(
            """SELECT state, COUNT(*) AS count,
                SUM(available_at<=:now) AS ready,
                MIN(CASE WHEN available_at<=:now THEN available_at END) AS oldest_ready,
                MIN(CASE WHEN available_at>:now THEN available_at END) AS next_available,
                SUM(lease_until<=:now) AS expired,
                MIN(CASE WHEN lease_until>:now THEN lease_until END) AS next_expiry
            FROM pipeline_jobs GROUP BY state""",
            {"now": observed},
        ).fetchall()
        for row in rows:
            states[row["state"]] = row["count"]
            if row["state"] == "pending":
                result["pending"] = {
                    "ready": row["ready"],
                    "delayed": row["count"] - row["ready"],
                    "oldest_ready_at": row["oldest_ready"],
                    "next_available_at": row["next_available"],
                }
            elif row["state"] == "running":
                result["running"] = {
                    "active": row["count"] - row["expired"],
                    "expired": row["expired"],
                    "next_lease_expiry": row["next_expiry"],
                }
    result["total"] = sum(states.values())
    return result
