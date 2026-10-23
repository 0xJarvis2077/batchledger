"""Read-only queue health projections without loading plans or claiming work."""

import time

from batchledger.errors import IntegrityError
from batchledger.pipeline.validation import timestamp
from batchledger.storage.database import Database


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
        installed = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='pipeline_schema'"
        ).fetchone()
        if installed is None:
            return result
        version = connection.execute(
            "SELECT version FROM pipeline_schema WHERE name='jobs'"
        ).fetchone()
        if version is None or version[0] != 1:
            raise IntegrityError("unsupported pipeline schema version")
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
