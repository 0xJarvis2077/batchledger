"""Failures in actual persisted snapshots and archives cannot publish valid-looking results."""

import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from batchledger.codec import canonical_json, parse_json
from batchledger.delivery import (
    ExportOptions,
    export_dataset,
    verify_bundle,
    diff_datasets,
)
from batchledger.delivery.diff_index import DiffIndex, DiffLimits
from batchledger.errors import IntegrityError
from batchledger.storage import Catalog, Workspace


class DeliveryIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        Workspace.initialize(self.root / "workspace")
        self.catalog = Catalog(self.root / "workspace")
        self.addCleanup(self.catalog.close)
        self.dataset = self.catalog.put("source", [{"id": 1, "v": "original"}])

    def test_corrupted_record_digest_blocks_export_and_diff(self):
        self.catalog.database.connection.execute(
            "UPDATE records SET digest=? WHERE dataset_id=?",
            ("0" * 64, self.dataset.id),
        )
        path = self.root / "bad.zip"
        with self.assertRaises(IntegrityError):
            export_dataset(self.catalog, self.dataset.id, path)
        with self.assertRaises(IntegrityError):
            diff_datasets(self.catalog, self.dataset.id, self.dataset.id, ["id"])
        self.assertFalse(path.exists())

    def test_changed_stream_after_preflight_is_detected(self):
        path = self.root / "bad.zip"

        def modified_records(*args):
            yield {"id": 1, "v": "changed"}

        with patch.object(self.catalog, "records", side_effect=modified_records):
            with self.assertRaises(IntegrityError):
                export_dataset(self.catalog, self.dataset.id, path)
        self.assertFalse(path.exists())

    def test_actual_zip_crc_corruption_has_integrity_error(self):
        path = self.root / "bundle.zip"
        export_dataset(self.catalog, self.dataset.id, path)
        content = path.read_bytes()
        self.assertIn(b"original", content)
        path.write_bytes(content.replace(b"original", b"modified", 1))
        with self.assertRaises(IntegrityError):
            verify_bundle(path)

    def test_truncated_archive_is_not_reported_as_verified(self):
        path = self.root / "bundle.zip"
        export_dataset(self.catalog, self.dataset.id, path)
        path.write_bytes(path.read_bytes()[:-20])
        with self.assertRaises(IntegrityError):
            verify_bundle(path)

    def test_undeclared_csv_is_rejected_even_when_name_is_allowlisted(self):
        original = self.root / "original.zip"
        export_dataset(self.catalog, self.dataset.id, original)
        modified = self.root / "modified.zip"
        with (
            zipfile.ZipFile(original) as source,
            zipfile.ZipFile(modified, "w") as target,
        ):
            for name in source.namelist():
                target.writestr(name, source.read(name))
            target.writestr("records.csv", b"id,v\n1,original\n")
        with self.assertRaisesRegex(IntegrityError, "options"):
            verify_bundle(modified)

    def test_declared_formula_policy_is_semantically_verified(self):
        dataset = self.catalog.put("formula", [{"id": 1, "v": "=1+1"}])
        original = self.root / "original.zip"
        export_dataset(
            self.catalog, dataset.id, original, ExportOptions(include_csv=True)
        )
        modified = self.root / "modified.zip"
        with zipfile.ZipFile(original) as archive:
            parts = {name: archive.read(name) for name in archive.namelist()}
        manifest = parse_json(parts["manifest.json"].decode())
        manifest["export"]["formula_escape"] = False
        parts["manifest.json"] = (canonical_json(manifest) + "\n").encode()
        with zipfile.ZipFile(modified, "w") as archive:
            for name, payload in parts.items():
                archive.writestr(name, payload)
        with self.assertRaisesRegex(IntegrityError, "CSV"):
            verify_bundle(modified)

    def test_reused_diff_context_starts_empty(self):
        index = DiffIndex(DiffLimits(max_rows=1))
        with index:
            index.add("left_rows", {"id": 1}, ["id"])
        with index:
            self.assertEqual(index.bytes, 0)
            index.add("left_rows", {"id": 2}, ["id"])

    def test_bundle_contains_no_destination_or_workspace_path(self):
        path = self.root / "bundle.zip"
        export_dataset(self.catalog, self.dataset.id, path)
        self.assertNotIn(str(self.root).encode(), path.read_bytes())
        result = verify_bundle(path)
        self.assertEqual(
            result["sha256"], hashlib.sha256(path.read_bytes()).hexdigest()
        )
