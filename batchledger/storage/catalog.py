"""Application-facing storage facade with explicit resource ownership."""

from collections.abc import Generator, Iterable
from pathlib import Path

from batchledger.storage.aliases import AliasRepository
from batchledger.storage.audit import read_events, verify_chain
from batchledger.storage.datasets import DatasetRepository
from batchledger.storage.identifiers import integer
from batchledger.storage.models import Dataset
from batchledger.storage.queries import inventory, lineage
from batchledger.storage.usage import storage_usage
from batchledger.storage.workspace import Workspace


class Catalog:
    """Open an initialized workspace for a unit of application work."""

    def __init__(self, root: Path) -> None:
        self.workspace = Workspace(root)
        self.database = self.workspace.database()
        self.datasets = DatasetRepository(self.database)
        self.aliases = AliasRepository(self.database)

    def resolve(self, reference: str) -> Dataset:
        """Full hashes identify snapshots; all other references are aliases."""
        if len(reference) == 64 and all(
            character in "0123456789abcdef" for character in reference
        ):
            return self.datasets.get(reference)
        return self.datasets.get(self.aliases.get(reference).dataset_id)

    def put(
        self,
        label: str,
        records: Iterable[dict],
        metadata: dict | None = None,
        parent_id: str | None = None,
    ) -> Dataset:
        return self.datasets.put(label, records, metadata, parent_id)

    def records(
        self, reference: str, after: int = -1, limit: int | None = None
    ) -> Generator[dict, None, None]:
        return self.datasets.iter_records(self.resolve(reference).id, after, limit)

    def events(self, after: int = 0, limit: int = 100) -> list[dict]:
        integer(after, "after")
        integer(limit, "limit", 1, 1000)
        return read_events(self.database.connection, after, limit)

    def summary(self) -> dict:
        return inventory(self.database)

    def usage(self, *, after: str = "", limit: int = 100) -> dict:
        """Report logical dataset payload sizes without changing catalog state."""
        return storage_usage(self.database, after=after, limit=limit)

    def lineage(self, reference: str, max_depth: int = 1000) -> list[Dataset]:
        return lineage(self.database, self.resolve(reference).id, max_depth)

    def verify_audit(self) -> dict:
        with self.database.transaction(write=False) as connection:
            return verify_chain(connection)

    def close(self) -> None:
        self.database.close()

    def __enter__(self) -> "Catalog":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()
