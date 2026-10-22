"""Formula-safe presentation must not merge distinct authoritative field names."""

import hashlib
from pathlib import Path
import tempfile
import unittest
import zipfile

from batchledger.codec import canonical_json, parse_json
from batchledger.delivery import ExportOptions, export_dataset, verify_bundle
from batchledger.delivery.csv_view import csv_lines
from batchledger.errors import IntegrityError, ValidationError
from batchledger.storage import Catalog, Workspace


class CsvCollisionTests(unittest.TestCase):
    def test_escaped_header_collision_fails_before_consuming_records(self):
        consumed = []

        def records():
            consumed.append(True)
            yield {}

        for first in ("=x", "+x", "-x", "@x", "  =x", "\tx"):
            with (
                self.subTest(first=first),
                self.assertRaisesRegex(ValidationError, "collide"),
            ):
                list(csv_lines(records(), [first, "'" + first]))
        self.assertEqual(consumed, [])

    def test_explicit_unescaped_policy_retains_distinct_header_names(self):
        self.assertEqual(
            b"".join(csv_lines([{"=x": 1, "'=x": 2}], ["=x", "'=x"], False)),
            b"=x,'=x\n1,2\n",
        )

    def test_export_collision_publishes_no_partial_bundle(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            Workspace.initialize(root / "workspace")
            with Catalog(root / "workspace") as catalog:
                dataset = catalog.put("collision", [{"=x": "first", "'=x": "second"}])
                target = root / "collision.zip"
                before = set(root.iterdir())
                with self.assertRaisesRegex(ValidationError, "collide"):
                    export_dataset(
                        catalog, dataset.id, target, ExportOptions(include_csv=True)
                    )
                self.assertEqual(set(root.iterdir()), before)
                self.assertFalse(target.exists())
                export_dataset(catalog, dataset.id, target)
                self.assertTrue(verify_bundle(target)["verified"])

    def test_rehashed_manifest_cannot_declare_ambiguous_escaped_headers(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            Workspace.initialize(root / "workspace")
            source = root / "source.zip"
            with Catalog(root / "workspace") as catalog:
                dataset = catalog.put("collision", [{"=x": "first", "'=x": "second"}])
                export_dataset(catalog, dataset.id, source)
            with zipfile.ZipFile(source) as archive:
                parts = {name: archive.read(name) for name in archive.namelist()}
            parts["records.csv"] = b"'=x,'=x\nfirst,second\n"
            manifest = parse_json(parts["manifest.json"].decode("utf8"))
            manifest["export"] = {
                "csv": True,
                "csv_columns": ["=x", "'=x"],
                "formula_escape": True,
            }
            manifest["files"]["records.csv"] = {
                "sha256": hashlib.sha256(parts["records.csv"]).hexdigest(),
                "bytes": len(parts["records.csv"]),
            }
            parts["manifest.json"] = (canonical_json(manifest) + "\n").encode("utf8")
            target = root / "ambiguous.zip"
            with zipfile.ZipFile(target, "w") as archive:
                for name, payload in parts.items():
                    archive.writestr(name, payload)
            with self.assertRaisesRegex(IntegrityError, "collide"):
                verify_bundle(target)
