"""Append-only hash-linked local audit events.

The chain detects accidental alteration inside a retained catalog. It is not a
signature: an administrator who can replace the entire database can rewrite it.
"""

import sqlite3
from typing import Any

from batchledger.codec import canonical_json, digest, parse_json
from batchledger.errors import IntegrityError
from batchledger.storage.clock import utc_now
from batchledger.storage.identifiers import name

GENESIS = "0" * 64


def append_event(connection: sqlite3.Connection, event: str, payload: dict) -> str:
    """Append inside the caller's write transaction, linking to its last event."""
    name(event, "event")
    latest = connection.execute(
        "SELECT hash FROM audit ORDER BY sequence DESC LIMIT 1"
    ).fetchone()
    previous = latest[0] if latest else GENESIS
    created = utc_now()
    encoded = canonical_json(payload)
    value = digest(
        {
            "event": event,
            "payload": parse_json(encoded),
            "created_at": created,
            "previous_hash": previous,
        }
    )
    connection.execute(
        "INSERT INTO audit(event,payload,created_at,previous_hash,hash) VALUES (?,?,?,?,?)",
        (event, encoded, created, previous, value),
    )
    return value


def read_events(
    connection: sqlite3.Connection, after: int = 0, limit: int = 100
) -> list[dict[str, Any]]:
    """Return a stable ascending sequence page."""
    result = []
    for row in connection.execute(
        "SELECT * FROM audit WHERE sequence > ? ORDER BY sequence LIMIT ?",
        (after, limit),
    ):
        item = dict(row)
        item["payload"] = parse_json(item["payload"])
        result.append(item)
    return result


def verify_chain(connection: sqlite3.Connection) -> dict:
    """Verify ordering, predecessor hashes and content hashes in one snapshot."""
    previous = GENESIS
    count = 0
    for row in connection.execute("SELECT * FROM audit ORDER BY sequence"):
        count += 1
        if row["sequence"] != count or row["previous_hash"] != previous:
            raise IntegrityError(
                f"audit chain discontinuity at event {row['sequence']}"
            )
        expected = digest(
            {
                "event": row["event"],
                "payload": parse_json(row["payload"]),
                "created_at": row["created_at"],
                "previous_hash": previous,
            }
        )
        if row["hash"] != expected:
            raise IntegrityError(f"audit content mismatch at event {row['sequence']}")
        previous = expected
    return {"events": count, "head": previous}
