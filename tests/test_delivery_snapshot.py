"""The reported bundle identity belongs to the exact private bytes verified."""

import hashlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from batchledger.delivery import ExportOptions, export_dataset, verify_bundle
from batchledger.delivery.streams import stable_snapshot
import batchledger.delivery.verify as implementation
from batchledger.errors import IntegrityError
from batchledger.storage import Catalog, Workspace


class StableSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)

    def test_snapshot_identity_and_private_copy_survive_source_mutation(self):
        path = self.root / "source"
        path.write_bytes(b"original")
        with stable_snapshot(path, 8) as (snapshot, summary):
            path.write_bytes(b"modified")
            self.assertEqual(snapshot.read(), b"original")
            self.assertEqual(summary["sha256"], hashlib.sha256(b"original").hexdigest())
            self.assertEqual(summary["bytes"], 8)
        self.assertTrue(snapshot.closed)

    def test_size_budget_is_inclusive_and_actual_growth_is_rejected(self):
        path = self.root / "source"
        path.write_bytes(b"1234")
        with stable_snapshot(path, 4) as (snapshot, summary):
            self.assertEqual(snapshot.read(), b"1234")
            self.assertEqual(summary["bytes"], 4)
        source = io.BytesIO(b"12345")
        with patch.object(Path, "open", return_value=source):
            with self.assertRaises(IntegrityError):
                with stable_snapshot(path, 4):
                    self.fail("oversized copy yielded a snapshot")
        self.assertTrue(source.closed)

    def test_private_copy_closes_when_consumer_is_interrupted(self):
        path = self.root / "source"
        path.write_bytes(b"data")
        with self.assertRaises(KeyboardInterrupt):
            with stable_snapshot(path, 4) as (snapshot, _):
                raise KeyboardInterrupt()
        self.assertTrue(snapshot.closed)

    def test_source_mutation_after_semantic_check_cannot_change_reported_hash(self):
        Workspace.initialize(self.root / "workspace")
        path = self.root / "bundle.zip"
        with Catalog(self.root / "workspace") as catalog:
            dataset = catalog.put("sample", [{"value": "A" * 300_000}])
            export_dataset(catalog, dataset.id, path, ExportOptions(include_csv=True))
        original = path.read_bytes()
        offset = original.rindex(b"A" * 300_000)
        original_check = implementation._verify_csv

        def mutate_source(archive, options, limits):
            original_check(archive, options, limits)
            with path.open("r+b") as target:
                target.seek(offset)
                target.write(b"B" * 300_000)

        with patch.object(implementation, "_verify_csv", side_effect=mutate_source):
            result = verify_bundle(path)
        self.assertTrue(result["verified"])
        self.assertEqual(result["dataset_id"], dataset.id)
        self.assertEqual(result["sha256"], hashlib.sha256(original).hexdigest())
        self.assertNotEqual(
            result["sha256"], hashlib.sha256(path.read_bytes()).hexdigest()
        )
        with self.assertRaises(IntegrityError):
            verify_bundle(path)
