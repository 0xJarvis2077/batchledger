"""Exports pin immutable snapshots and publish deterministic complete files."""

import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from batchledger.codec import parse_json
from batchledger.delivery import BundleLimits, ExportOptions, export_dataset
from batchledger.errors import ConflictError, IntegrityError, ValidationError
from batchledger.storage import Catalog, Workspace


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        workspace = Workspace.initialize(self.root / "workspace")
        self.catalog = Catalog(workspace.root)
        self.addCleanup(self.catalog.close)
        self.dataset = self.catalog.put(
            "synthetic",
            [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}],
            {"kind": "synthetic"},
        )

    def test_required_members_and_hashes_are_present(self):
        path = self.root / "bundle.zip"
        result = export_dataset(self.catalog, self.dataset.id, path)
        self.assertEqual(
            result["sha256"], hashlib.sha256(path.read_bytes()).hexdigest()
        )
        self.assertEqual(result["rows"], 2)
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(
                archive.namelist(),
                ["manifest.json", "provenance.json", "records.jsonl"],
            )
            manifest = parse_json(archive.read("manifest.json").decode())
            self.assertEqual(manifest["dataset"]["id"], self.dataset.id)
            self.assertEqual(
                archive.read("records.jsonl"),
                b'{"id":1,"name":"a"}\n{"id":2,"name":"b"}\n',
            )
            for filename, expected in manifest["files"].items():
                data = archive.read(filename)
                self.assertEqual(hashlib.sha256(data).hexdigest(), expected["sha256"])
                self.assertEqual(len(data), expected["bytes"])

    def test_repeated_export_is_byte_identical_in_different_paths(self):
        first = self.root / "first.zip"
        second = self.root / "another" / "second.zip"
        export_dataset(
            self.catalog, self.dataset.id, first, ExportOptions(include_csv=True)
        )
        export_dataset(
            self.catalog, self.dataset.id, second, ExportOptions(include_csv=True)
        )
        self.assertEqual(first.read_bytes(), second.read_bytes())
        with zipfile.ZipFile(first) as archive:
            for info in archive.infolist():
                self.assertEqual(info.date_time, (1980, 1, 1, 0, 0, 0))
                self.assertEqual(info.compress_type, zipfile.ZIP_STORED)
                self.assertEqual(info.external_attr >> 16, 0o100644)

    def test_optional_csv_options_recorded_and_formula_escaped(self):
        dataset = self.catalog.put("formula", [{"b": "=1+1", "a": {"x": [1]}}])
        path = self.root / "csv.zip"
        export_dataset(self.catalog, dataset.id, path, ExportOptions(True, ("b", "a")))
        with zipfile.ZipFile(path) as archive:
            manifest = parse_json(archive.read("manifest.json").decode())
            self.assertEqual(manifest["export"]["csv_columns"], ["b", "a"])
            self.assertIn(b"'=1+1", archive.read("records.csv"))
            self.assertNotIn(b"'=1+1", archive.read("records.jsonl"))

    def test_csv_column_discovery_covers_late_fields(self):
        dataset = self.catalog.put("sparse", [{"z": 1}, {"a": 2}])
        path = self.root / "sparse.zip"
        export_dataset(self.catalog, dataset.id, path, ExportOptions(include_csv=True))
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(archive.read("records.csv"), b"a,z\n,1\n2,\n")

    def test_existing_destination_is_untouched(self):
        path = self.root / "bundle.zip"
        path.write_bytes(b"existing")
        with self.assertRaises(ConflictError):
            export_dataset(self.catalog, self.dataset.id, path)
        self.assertEqual(path.read_bytes(), b"existing")

    def test_dangling_symlink_destination_is_rejected(self):
        path = self.root / "bundle.zip"
        path.symlink_to(self.root / "missing")
        with self.assertRaises(ConflictError):
            export_dataset(self.catalog, self.dataset.id, path)
        self.assertTrue(path.is_symlink())

    def test_failed_archive_write_leaves_no_package_or_spools(self):
        path = self.root / "bundle.zip"
        with patch(
            "batchledger.delivery.export.write_archive",
            side_effect=OSError("disk full"),
        ):
            with self.assertRaisesRegex(OSError, "disk full"):
                export_dataset(self.catalog, self.dataset.id, path)
        self.assertFalse(path.exists())
        self.assertEqual(list(self.root.glob(".batchledger-delivery-*")), [])

    def test_concurrent_publication_does_not_overwrite_winner(self):
        path = self.root / "bundle.zip"
        from batchledger.delivery.archive import publish_archive

        def raced(staging, destination):
            destination.write_bytes(b"winner")
            publish_archive(staging, destination)

        with patch("batchledger.delivery.export.publish_archive", side_effect=raced):
            with self.assertRaises(ConflictError):
                export_dataset(self.catalog, self.dataset.id, path)
        self.assertEqual(path.read_bytes(), b"winner")

    def test_export_limits_do_not_publish_partial_content(self):
        examples = [
            BundleLimits(max_record_bytes=4),
            BundleLimits(max_member_bytes=10),
            BundleLimits(max_archive_bytes=10),
            BundleLimits(max_total_bytes=100),
            BundleLimits(max_manifest_bytes=50),
            BundleLimits(max_rows=1),
        ]
        for index, limits in enumerate(examples):
            path = self.root / f"limited-{index}.zip"
            with (
                self.subTest(index=index),
                self.assertRaises((ValidationError, IntegrityError)),
            ):
                export_dataset(self.catalog, self.dataset.id, path, limits=limits)
            self.assertFalse(path.exists())

    def test_empty_dataset_is_exportable(self):
        dataset = self.catalog.put("empty", [])
        path = self.root / "empty.zip"
        export_dataset(self.catalog, dataset.id, path, ExportOptions(include_csv=True))
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(archive.read("records.jsonl"), b"")
            self.assertEqual(archive.read("records.csv"), b"\n")

    def test_csv_rejects_omitted_fields_and_column_limit(self):
        for options, limits in (
            (ExportOptions(True, ("id",)), BundleLimits()),
            (ExportOptions(True), BundleLimits(max_csv_columns=1)),
        ):
            with self.assertRaises(ValidationError):
                export_dataset(
                    self.catalog,
                    self.dataset.id,
                    self.root / "bad.zip",
                    options,
                    limits,
                )

    def test_alias_is_pinned_to_the_resolved_snapshot(self):
        self.catalog.aliases.set("latest", self.dataset.id)
        path = self.root / "alias.zip"
        result = export_dataset(self.catalog, "latest", path)
        self.assertEqual(result["dataset_id"], self.dataset.id)
