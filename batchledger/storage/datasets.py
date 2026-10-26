"""Transactional immutable dataset creation and bounded record reads."""

from collections.abc import Generator, Iterable
import hashlib
import uuid

from batchledger.codec import canonical_json, digest, parse_json
from batchledger.errors import IntegrityError, NotFoundError, ValidationError
from batchledger.storage.audit import append_event
from batchledger.storage.clock import utc_now
from batchledger.storage.database import Database
from batchledger.storage.identifiers import content_id, integer, name, object_value
from batchledger.storage.models import Dataset, stored_object


def dataset_identity(
    label: str, content_hash: str, metadata: dict, parent: str | None
) -> str:
    """Names, lineage and semantic metadata distinguish snapshots of identical rows."""
    return digest(
        {
            "version": 1,
            "name": label,
            "content_hash": content_hash,
            "metadata": metadata,
            "parent_id": parent,
        }
    )


class DatasetRepository:
    """Persist data and provenance together or publish nothing."""

    def __init__(self, database: Database) -> None:
        self.database = database

    def get(self, identifier: str) -> Dataset:
        content_id(identifier)
        row = self.database.connection.execute(
            "SELECT * FROM datasets WHERE id=?", (identifier,)
        ).fetchone()
        if row is None:
            raise NotFoundError(f"dataset not found: {identifier}")
        return Dataset.from_row(row)

    def put(
        self,
        label: str,
        records: Iterable[dict],
        metadata: dict | None = None,
        parent_id: str | None = None,
    ) -> Dataset:
        """Store one bounded stream atomically, deduplicating identical snapshots.

        A temporary identity is visible only within this transaction. The final
        identity is computed while consuming the stream; row payloads never need
        to be collected in Python memory. Source iteration failures roll back all
        rows, the dataset header, and the audit event.
        """
        name(label, "dataset name")
        details = {} if metadata is None else metadata
        encoded_metadata = canonical_json(details)
        object_value(details, "metadata")
        if (
            len(encoded_metadata.encode("utf-8"))
            > self.database.config.max_metadata_bytes
        ):
            raise ValidationError("dataset metadata exceeds workspace limit")
        if parent_id is not None:
            content_id(parent_id)
        temporary = "staging-" + uuid.uuid4().hex
        created = utc_now()
        hasher = hashlib.sha256()
        count = 0
        with self.database.transaction() as connection:
            if (
                parent_id is not None
                and connection.execute(
                    "SELECT 1 FROM datasets WHERE id=?", (parent_id,)
                ).fetchone()
                is None
            ):
                raise NotFoundError("parent dataset does not exist")
            connection.execute(
                "INSERT INTO datasets VALUES(?,?,?,?,?,?,?)",
                (temporary, label, created, 0, "", encoded_metadata, parent_id),
            )
            for record in records:
                if count >= self.database.config.max_dataset_rows:
                    raise ValidationError("dataset row limit exceeded")
                encoded = canonical_json(record)
                object_value(record)
                data = encoded.encode("utf-8")
                if len(data) > self.database.config.max_record_bytes:
                    raise ValidationError(
                        f"record {count + 1} exceeds workspace byte limit"
                    )
                hasher.update(data + b"\n")
                connection.execute(
                    "INSERT INTO records VALUES(?,?,?,?)",
                    (temporary, count, encoded, hashlib.sha256(data).hexdigest()),
                )
                count += 1
            content_hash = hasher.hexdigest()
            identifier = dataset_identity(
                label, content_hash, parse_json(encoded_metadata), parent_id
            )
            existing = connection.execute(
                "SELECT * FROM datasets WHERE id=?", (identifier,)
            ).fetchone()
            if existing is not None:
                connection.execute(
                    "DELETE FROM records WHERE dataset_id=?", (temporary,)
                )
                connection.execute("DELETE FROM datasets WHERE id=?", (temporary,))
                return Dataset.from_row(existing)
            connection.execute(
                "INSERT INTO datasets VALUES(?,?,?,?,?,?,?)",
                (
                    identifier,
                    label,
                    created,
                    count,
                    content_hash,
                    encoded_metadata,
                    parent_id,
                ),
            )
            connection.execute(
                "UPDATE records SET dataset_id=? WHERE dataset_id=?",
                (identifier, temporary),
            )
            connection.execute("DELETE FROM datasets WHERE id=?", (temporary,))
            append_event(
                connection,
                "dataset.created",
                {
                    "id": identifier,
                    "name": label,
                    "row_count": count,
                    "parent_id": parent_id,
                },
            )
        return self.get(identifier)

    def iter_records(
        self, identifier: str, after: int = -1, limit: int | None = None
    ) -> Generator[dict, None, None]:
        """Yield an ordered snapshot using a separate connection from writers.

        Close the iterator when stopping early to release its snapshot promptly.
        Ordinals are zero based; after=-1 starts before the first record.
        """
        content_id(identifier)
        integer(after, "after", -1)
        if limit is not None:
            integer(limit, "limit", 1, 1000000)
        self.get(identifier)
        with Database(self.database.path, self.database.config) as reader:
            with reader.transaction(write=False) as connection:
                query = "SELECT payload FROM records WHERE dataset_id=? AND ordinal>? ORDER BY ordinal"
                parameters: tuple = (identifier, after)
                if limit is not None:
                    query += " LIMIT ?"
                    parameters += (limit,)
                for row in connection.execute(query, parameters):
                    yield stored_object(row[0], "record")

    def list(
        self, label: str | None = None, after: str = "", limit: int = 100
    ) -> list[Dataset]:
        integer(limit, "limit", 1, 1000)
        if after:
            content_id(after)
        if label is not None:
            name(label)
        query = "SELECT * FROM datasets WHERE id > ?"
        parameters: tuple = (after,)
        if label is not None:
            query += " AND name=?"
            parameters += (label,)
        query += " ORDER BY id LIMIT ?"
        return [
            Dataset.from_row(row)
            for row in self.database.connection.execute(query, parameters + (limit,))
        ]

    def verify(self, identifier: str) -> dict:
        """Recompute row, dataset and identity hashes rather than trusting metadata."""
        with self.database.transaction(write=False) as connection:
            item = self.get(identifier)
            hasher = hashlib.sha256()
            count = 0
            for row in connection.execute(
                "SELECT * FROM records WHERE dataset_id=? ORDER BY ordinal",
                (identifier,),
            ):
                if row["ordinal"] != count:
                    raise IntegrityError("dataset ordinals are discontinuous")
                encoded = row["payload"].encode("utf-8")
                if (
                    canonical_json(stored_object(row["payload"], "record"))
                    != row["payload"]
                ):
                    raise IntegrityError("record is not canonical JSON")
                if hashlib.sha256(encoded).hexdigest() != row["digest"]:
                    raise IntegrityError(f"record digest mismatch at ordinal {count}")
                hasher.update(encoded + b"\n")
                count += 1
            if count != item.row_count or hasher.hexdigest() != item.content_hash:
                raise IntegrityError("dataset count or content hash mismatch")
            expected = dataset_identity(
                item.name, item.content_hash, item.metadata, item.parent_id
            )
            if expected != identifier:
                raise IntegrityError("dataset identity mismatch")
            return {"id": identifier, "rows": count, "verified": True}
