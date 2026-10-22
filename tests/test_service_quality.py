from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from batchledger.errors import IntegrityError, ValidationError
from batchledger.quality import QualitySpec, validate_records
from batchledger.services.quality import load_quality_report, run_quality
from batchledger.storage.catalog import Catalog
from batchledger.storage.workspace import Workspace


class PersistentQualityTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        Workspace.initialize(self.root)
        self.catalog = Catalog(self.root)
        self.addCleanup(self.catalog.close)
        self.source = self.catalog.put("raw", [{"id": 1}, {"id": 1}, {"id": 2}])
        self.spec = QualitySpec.from_dict(
            {
                "rules": [{"id": "unique-id", "kind": "unique", "fields": ["id"]}],
                "max_errors": 0,
            }
        )

    def test_partitions_report_and_receipt_are_reproducible(self):
        first = run_quality(self.catalog, self.source.id, "gate", self.spec)
        second = run_quality(self.catalog, self.source.id, "gate", self.spec)
        self.assertEqual(first, second)
        self.assertFalse(first["passed"])
        self.assertEqual(
            list(self.catalog.records(first["dataset_id"])), [{"id": 1}, {"id": 2}]
        )
        self.assertEqual(list(self.catalog.records(first["rejected_id"])), [{"id": 1}])
        expected = validate_records(
            self.catalog.records(self.source.id), self.spec
        ).report
        self.assertEqual(
            load_quality_report(self.catalog, first["report_id"]), expected
        )
        self.assertEqual(
            self.catalog.resolve(first["dataset_id"]).parent_id, self.source.id
        )
        self.assertEqual(self.catalog.summary()["datasets"], 6)

    def test_gate_budget_can_explicitly_accept_quarantined_rows(self):
        spec = QualitySpec.from_dict({**self.spec.to_dict(), "max_errors": 1})
        result = run_quality(self.catalog, self.source.id, "gate", spec)
        self.assertTrue(result["passed"])
        self.assertEqual(result["counts"]["rejected"], 1)

    def test_hard_limit_returns_no_partial_quality_publication(self):
        spec = QualitySpec.from_dict({"max_records": 1})
        with self.assertRaises(ValidationError):
            run_quality(self.catalog, self.source.id, "gate", spec)
        self.assertEqual(self.catalog.summary()["datasets"], 1)

    def test_storage_failure_does_not_publish_receipt_and_retry_recovers(self):
        original = self.catalog.put

        def fail_report(label, records, metadata=None, parent_id=None):
            if label.endswith(".report"):
                raise OSError("synthetic disk failure")
            return original(label, records, metadata, parent_id)

        with patch.object(self.catalog, "put", side_effect=fail_report):
            with self.assertRaises(OSError):
                run_quality(self.catalog, self.source.id, "gate", self.spec)
        self.assertEqual(self.catalog.datasets.list(label="gate.receipt"), [])
        result = run_quality(self.catalog, self.source.id, "gate", self.spec)
        self.assertTrue(self.catalog.resolve(result["receipt_id"]))
        self.assertEqual(self.catalog.summary()["datasets"], 6)

    def test_tampered_input_is_detected_before_publication(self):
        self.catalog.database.connection.execute(
            "UPDATE records SET payload='{}' WHERE dataset_id=?", (self.source.id,)
        )
        with self.assertRaises(IntegrityError):
            run_quality(self.catalog, self.source.id, "gate", self.spec)
        self.assertEqual(self.catalog.summary()["datasets"], 1)
