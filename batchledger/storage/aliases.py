"""Optimistic alias updates keep human references separate from immutable data."""

from batchledger.errors import ConflictError, NotFoundError, ValidationError
from batchledger.storage.audit import append_event
from batchledger.storage.clock import utc_now
from batchledger.storage.database import Database
from batchledger.storage.identifiers import content_id, integer, name
from batchledger.storage.models import Alias


class AliasRepository:
    """Mutable names with compare-and-swap revisions; datasets are never updated."""

    def __init__(self, database: Database) -> None:
        self.database = database

    def get(self, label: str) -> Alias:
        name(label, "alias")
        row = self.database.connection.execute(
            "SELECT * FROM aliases WHERE name=?", (label,)
        ).fetchone()
        if row is None:
            raise NotFoundError(f"alias not found: {label}")
        return Alias(**dict(row))

    def set(self, label: str, identifier: str, expected_revision: int = 0) -> Alias:
        """Create with revision zero; update only from the exact known revision."""
        name(label, "alias")
        content_id(identifier)
        if len(label) == 64 and all(
            character in "0123456789abcdef" for character in label
        ):
            raise ValidationError(
                "alias must not look like a dataset content identifier"
            )
        integer(expected_revision, "expected_revision")
        with self.database.transaction() as connection:
            if (
                connection.execute(
                    "SELECT 1 FROM datasets WHERE id=?", (identifier,)
                ).fetchone()
                is None
            ):
                raise NotFoundError("alias target dataset does not exist")
            current = connection.execute(
                "SELECT * FROM aliases WHERE name=?", (label,)
            ).fetchone()
            actual = current["revision"] if current else 0
            if actual != expected_revision:
                raise ConflictError(
                    f"alias revision changed: expected {expected_revision}, found {actual}"
                )
            revision = actual + 1
            updated = utc_now()
            connection.execute(
                """INSERT INTO aliases VALUES(?,?,?,?)
                ON CONFLICT(name) DO UPDATE SET dataset_id=excluded.dataset_id,
                revision=excluded.revision, updated_at=excluded.updated_at""",
                (label, identifier, revision, updated),
            )
            append_event(
                connection,
                "alias.updated",
                {
                    "name": label,
                    "dataset_id": identifier,
                    "revision": revision,
                    "previous_id": current["dataset_id"] if current else None,
                },
            )
        return Alias(label, identifier, revision, updated)

    def list_page(
        self, *, after: str = "", limit: int = 100
    ) -> tuple[list[Alias], str | None]:
        """Read a bounded name-ordered page and an exact continuation cursor.

        The empty cursor starts before every name. A nonempty cursor need not
        identify an existing alias. Each call observes current alias revisions;
        traversal does not reserve a snapshot across separate calls.
        """
        if after != "":
            name(after, "after")
        integer(limit, "limit", 1, 1000)
        values = [
            Alias(**dict(row))
            for row in self.database.connection.execute(
                "SELECT * FROM aliases WHERE name > ? ORDER BY name LIMIT ?",
                (after, limit + 1),
            )
        ]
        page = values[:limit]
        next_after = page[-1].name if len(values) > limit else None
        return page, next_after

    def list(self) -> list[Alias]:
        """Return all aliases in name order (the original unbounded API)."""
        return [
            Alias(**dict(row))
            for row in self.database.connection.execute(
                "SELECT * FROM aliases ORDER BY name"
            )
        ]
