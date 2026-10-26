"""Read-only logical payload accounting from one consistent catalog snapshot."""

from batchledger.storage.database import Database
from batchledger.storage.identifiers import content_id, integer


def storage_usage(database: Database, *, after: str = "", limit: int = 100) -> dict:
    """Count stored UTF-8 payload bytes, with a bounded dataset-ID page.

    Each record contributes its stored JSON bytes plus one JSONL newline.
    Metadata contributes its stored UTF-8 bytes without a newline. These are
    logical payload sizes, not SQLite file sizes or estimates of reclaimable
    space. The report does not verify content or interpret dataset references.
    """
    if after != "":
        content_id(after)
    integer(limit, "limit", 1, 1000)
    with database.transaction(write=False) as connection:
        datasets = connection.execute(
            """SELECT COUNT(*) AS datasets,
                      COALESCE(SUM(length(CAST(metadata AS BLOB))), 0) AS metadata_bytes
               FROM datasets"""
        ).fetchone()
        records = connection.execute(
            """SELECT COUNT(*) AS records,
                      COALESCE(SUM(length(CAST(payload AS BLOB)) + 1), 0) AS record_bytes
               FROM records"""
        ).fetchone()
        values = connection.execute(
            """SELECT d.id, d.name,
                      length(CAST(d.metadata AS BLOB)) AS metadata_bytes,
                      (SELECT COUNT(*) FROM records AS r
                       WHERE r.dataset_id=d.id) AS records,
                      (SELECT COALESCE(SUM(length(CAST(r.payload AS BLOB)) + 1), 0)
                       FROM records AS r WHERE r.dataset_id=d.id) AS record_bytes
               FROM datasets AS d WHERE d.id > ? ORDER BY d.id LIMIT ?""",
            (after, limit + 1),
        ).fetchall()
        page = [dict(row) for row in values[:limit]]
        has_more = len(values) > limit
        return {
            "scope": "logical_dataset_payload",
            "totals": {**dict(datasets), **dict(records)},
            "datasets": page,
            "has_more": has_more,
            "next_after": page[-1]["id"] if has_more else None,
        }
