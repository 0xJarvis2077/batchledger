from pathlib import Path
import tempfile
import unittest

from batchledger.errors import ConflictError, NotFoundError
from batchledger.storage.aliases import AliasRepository
from batchledger.storage.database import Database
from batchledger.storage.datasets import DatasetRepository


class AliasTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.database = Database(Path(self.folder.name) / "db")
        self.addCleanup(self.folder.cleanup)
        self.addCleanup(self.database.close)
        self.datasets = DatasetRepository(self.database)
        self.aliases = AliasRepository(self.database)

    def test_create_update_and_stale_revision(self):
        first = self.datasets.put("data", [{"n": 1}])
        second = self.datasets.put("data", [{"n": 2}])
        created = self.aliases.set("current", first.id)
        self.assertEqual(created.revision, 1)
        changed = self.aliases.set("current", second.id, expected_revision=1)
        self.assertEqual(changed.revision, 2)
        with self.assertRaises(ConflictError):
            self.aliases.set("current", first.id, expected_revision=1)
        self.assertEqual(self.aliases.get("current").dataset_id, second.id)
        self.assertEqual(list(self.datasets.iter_records(first.id)), [{"n": 1}])

    def test_missing_target_and_alias(self):
        with self.assertRaises(NotFoundError):
            self.aliases.set("missing", "f" * 64)
        with self.assertRaises(NotFoundError):
            self.aliases.get("missing")
        self.assertEqual(self.aliases.list(), [])

    def test_two_connections_cannot_overwrite_same_revision(self):
        item = self.datasets.put("data", [{}])
        self.aliases.set("current", item.id)
        with Database(self.database.path) as other:
            competing = AliasRepository(other)
            revision = competing.get("current").revision
            self.aliases.set("current", item.id, expected_revision=revision)
            with self.assertRaises(ConflictError):
                competing.set("current", item.id, expected_revision=revision)

    def test_sorted_aliases_and_audit(self):
        item = self.datasets.put("data", [])
        self.aliases.set("zeta", item.id)
        self.aliases.set("alpha", item.id)
        self.assertEqual(
            [alias.name for alias in self.aliases.list()], ["alpha", "zeta"]
        )
        self.assertEqual(
            self.database.connection.execute("SELECT COUNT(*) FROM audit").fetchone()[
                0
            ],
            3,
        )
