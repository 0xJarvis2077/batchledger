"""Read-only catalog projections with bounded lineage traversal."""

from batchledger.errors import IntegrityError, NotFoundError, ValidationError
from batchledger.storage.database import Database
from batchledger.storage.identifiers import content_id, integer
from batchledger.storage.models import Dataset


def inventory(database: Database) -> dict:
    """Collect counts from one read snapshot to avoid mismatched totals."""
    with database.transaction(write=False) as connection:
        datasets = connection.execute(
            "SELECT COUNT(*), COALESCE(SUM(row_count),0) FROM datasets"
        ).fetchone()
        aliases = connection.execute("SELECT COUNT(*) FROM aliases").fetchone()[0]
        events = connection.execute("SELECT COUNT(*) FROM audit").fetchone()[0]
        return {
            "datasets": datasets[0],
            "records": datasets[1],
            "aliases": aliases,
            "audit_events": events,
            "schema_version": connection.execute("PRAGMA user_version").fetchone()[0],
        }


def lineage(
    database: Database, identifier: str, max_depth: int = 1000
) -> list[Dataset]:
    """Return self then ancestors, detecting corrupt cycles and excessive depth."""
    content_id(identifier)
    integer(max_depth, "max_depth", 1, 10000)
    seen = set()
    result: list[Dataset] = []
    with database.transaction(write=False) as connection:
        current: str | None = identifier
        while current is not None:
            if current in seen:
                raise IntegrityError("cycle in dataset lineage")
            if len(result) >= max_depth:
                raise ValidationError("lineage depth exceeds configured limit")
            seen.add(current)
            row = connection.execute(
                "SELECT * FROM datasets WHERE id=?", (current,)
            ).fetchone()
            if row is None:
                raise NotFoundError(f"lineage dataset missing: {current}")
            item = Dataset.from_row(row)
            result.append(item)
            current = item.parent_id
    return result


def children(database: Database, identifier: str, limit: int = 100) -> list[Dataset]:
    content_id(identifier)
    integer(limit, "limit", 1, 1000)
    return [
        Dataset.from_row(row)
        for row in database.connection.execute(
            "SELECT * FROM datasets WHERE parent_id=? ORDER BY id LIMIT ?",
            (identifier, limit),
        )
    ]
