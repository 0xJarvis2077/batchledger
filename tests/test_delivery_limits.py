"""Resource and option failures must remain explicit at public boundaries."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from batchledger.delivery import (
    BundleLimits,
    ExportOptions,
    diff_datasets,
    export_dataset,
    verify_bundle,
)
from batchledger.delivery.archive import write_archive
from batchledger.errors import IntegrityError, ValidationError
from batchledger.storage import Catalog, Workspace


class PublicBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        Workspace.initialize(self.root / "workspace")
        self.catalog = Catalog(self.root / "workspace")
        self.addCleanup(self.catalog.close)
        self.dataset = self.catalog.put("data", [{"id": 1}])

    def test_falsy_invalid_options_are_not_treated_as_defaults(self):
        for invalid in ({}, [], False):
            with self.subTest(value=invalid):
                with self.assertRaises(ValidationError):
                    export_dataset(
                        self.catalog, self.dataset.id, self.root / "bad.zip", invalid
                    )
                with self.assertRaises(ValidationError):
                    export_dataset(
                        self.catalog,
                        self.dataset.id,
                        self.root / "bad.zip",
                        limits=invalid,
                    )
                with self.assertRaises(ValidationError):
                    verify_bundle(self.root / "missing.zip", invalid)
                with self.assertRaises(ValidationError):
                    diff_datasets(
                        self.catalog,
                        self.dataset.id,
                        self.dataset.id,
                        ["id"],
                        limits=invalid,
                    )

    def test_empty_field_name_allowed_in_json_but_rejected_for_csv(self):
        dataset = self.catalog.put("empty-key", [{"": 1}])
        export_dataset(self.catalog, dataset.id, self.root / "json.zip")
        with self.assertRaisesRegex(ValidationError, "empty field"):
            export_dataset(
                self.catalog,
                dataset.id,
                self.root / "csv.zip",
                ExportOptions(include_csv=True),
            )

    def test_explicit_unused_columns_still_respect_column_budget(self):
        with self.assertRaisesRegex(ValidationError, "column limit"):
            export_dataset(
                self.catalog,
                self.dataset.id,
                self.root / "bad.zip",
                ExportOptions(True, ("id", "extra")),
                BundleLimits(max_csv_columns=1),
            )

    def test_total_limit_includes_manifest_itself(self):
        path = self.root / "good.zip"
        export_dataset(self.catalog, self.dataset.id, path)
        with zipfile.ZipFile(path) as archive:
            total_without_manifest = sum(
                item.file_size
                for item in archive.infolist()
                if item.filename != "manifest.json"
            )
        with self.assertRaisesRegex(ValidationError, "total expanded"):
            export_dataset(
                self.catalog,
                self.dataset.id,
                self.root / "bad.zip",
                limits=BundleLimits(max_total_bytes=total_without_manifest + 1),
            )

    def test_archive_size_limit_includes_central_directory(self):
        empty = self.root / "empty"
        empty.write_bytes(b"")
        with self.assertRaisesRegex(ValidationError, "archive"):
            write_archive({"empty": empty}, self.root / "bad.zip", 40)

    def test_deflated_bundle_is_accepted_by_independent_verifier(self):
        original = self.root / "stored.zip"
        export_dataset(self.catalog, self.dataset.id, original)
        compressed = self.root / "deflated.zip"
        with (
            zipfile.ZipFile(original) as source,
            zipfile.ZipFile(
                compressed, "w", compression=zipfile.ZIP_DEFLATED
            ) as target,
        ):
            for name in source.namelist():
                target.writestr(name, source.read(name))
        self.assertTrue(verify_bundle(compressed)["verified"])

    def test_diff_rechecks_source_while_indexing(self):
        def replaced(*args):
            yield {"id": 2}

        with patch.object(self.catalog, "records", side_effect=replaced):
            with self.assertRaisesRegex(IntegrityError, "indexing"):
                diff_datasets(self.catalog, self.dataset.id, self.dataset.id, ["id"])
