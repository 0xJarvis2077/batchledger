from pathlib import Path
import tempfile
import unittest

from batchledger.errors import IntegrityError, ValidationError
from batchledger.storage.catalog import Catalog
from batchledger.storage.queries import children
from batchledger.storage.workspace import Workspace


class QueryTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        Workspace.initialize(self.root)
        self.catalog = Catalog(self.root)
        self.addCleanup(self.folder.cleanup)
        self.addCleanup(self.catalog.close)

    def test_snapshot_counts_and_resolution(self):
        item = self.catalog.put("data", [{"id": 1}, {"id": 2}])
        self.catalog.aliases.set("latest", item.id)
        self.assertEqual(self.catalog.resolve("latest"), item)
        self.assertEqual(self.catalog.resolve(item.id), item)
        self.assertEqual(list(self.catalog.records("latest", limit=1)), [{"id": 1}])
        self.assertEqual(
            self.catalog.summary(),
            {
                "datasets": 1,
                "records": 2,
                "aliases": 1,
                "audit_events": 2,
                "schema_version": 1,
            },
        )
        self.assertEqual(len(self.catalog.events()), 2)
        self.assertEqual(self.catalog.verify_audit()["events"], 2)

    def test_lineage_and_depth(self):
        first = self.catalog.put("raw", [{"a": 1}])
        second = self.catalog.put("clean", [{"a": 1}], parent_id=first.id)
        third = self.catalog.put("final", [{"a": 1}], parent_id=second.id)
        self.assertEqual(
            [item.id for item in self.catalog.lineage(third.id)],
            [third.id, second.id, first.id],
        )
        self.assertEqual(children(self.catalog.database, first.id), [second])
        with self.assertRaises(ValidationError):
            self.catalog.lineage(third.id, max_depth=2)

    def test_corrupt_lineage_cycle_is_bounded(self):
        item = self.catalog.put("raw", [{}])
        self.catalog.database.connection.execute(
            "UPDATE datasets SET parent_id=? WHERE id=?", (item.id, item.id)
        )
        with self.assertRaises(IntegrityError):
            self.catalog.lineage(item.id)

    def test_event_bounds(self):
        for kwargs in ({"after": -1}, {"limit": 0}, {"limit": True}):
            with self.assertRaises(ValidationError):
                self.catalog.events(**kwargs)
