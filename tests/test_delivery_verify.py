"""Independent verification recomputes semantic evidence, not just checksums."""

import hashlib
from pathlib import Path
import tempfile
import unittest
import zipfile

from batchledger.codec import canonical_json, parse_json
from batchledger.delivery import (
    BundleLimits,
    ExportOptions,
    export_dataset,
    verify_bundle,
)
from batchledger.delivery.provenance import make_provenance
from batchledger.errors import IntegrityError, NotFoundError
from batchledger.storage import Catalog, Workspace
from batchledger.storage.datasets import dataset_identity


class VerificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        Workspace.initialize(self.root / "workspace")
        with Catalog(self.root / "workspace") as catalog:
            parent = catalog.put("source", [{"id": 0}])
            dataset = catalog.put(
                "output", [{"id": 1, "value": "x"}], {"stage": "synthetic"}, parent.id
            )
            self.dataset_id = dataset.id
            self.path = self.root / "bundle.zip"
            export_dataset(
                catalog, dataset.id, self.path, ExportOptions(include_csv=True)
            )
        with zipfile.ZipFile(self.path) as archive:
            self.parts = {name: archive.read(name) for name in archive.namelist()}

    def rewrite(self, parts):
        path = self.root / "modified.zip"
        with zipfile.ZipFile(path, "w") as archive:
            for name, data in parts.items():
                archive.writestr(name, data)
        return path

    def refresh(self, parts, *, row_count=None):
        manifest = parse_json(parts["manifest.json"].decode())
        header = manifest["dataset"]
        header["content_hash"] = hashlib.sha256(parts["records.jsonl"]).hexdigest()
        if row_count is not None:
            header["row_count"] = row_count
        header["id"] = dataset_identity(
            header["name"],
            header["content_hash"],
            header["metadata"],
            header["parent_id"],
        )
        parts["provenance.json"] = (
            canonical_json(make_provenance(header)) + "\n"
        ).encode()
        for name in manifest["files"]:
            manifest["files"][name] = {
                "sha256": hashlib.sha256(parts[name]).hexdigest(),
                "bytes": len(parts[name]),
            }
        parts["manifest.json"] = (canonical_json(manifest) + "\n").encode()
        return parts

    def test_verification_requires_no_original_workspace(self):
        result = verify_bundle(self.path)
        self.assertTrue(result["verified"])
        self.assertEqual(result["dataset_id"], self.dataset_id)
        self.assertEqual(result["rows"], 1)
        self.assertEqual(result["authenticity"], "not_authenticated")

    def test_content_corruption_is_detected(self):
        parts = dict(self.parts)
        parts["records.jsonl"] = parts["records.jsonl"].replace(b'"x"', b'"y"')
        with self.assertRaisesRegex(IntegrityError, "Checksum"):
            verify_bundle(self.rewrite(parts))

    def test_recomputed_hash_cannot_hide_row_count_mismatch(self):
        parts = self.refresh(dict(self.parts), row_count=2)
        with self.assertRaisesRegex(IntegrityError, "row count"):
            verify_bundle(self.rewrite(parts))

    def test_noncanonical_jsonl_fails_even_with_consistent_manifest_hashes(self):
        parts = dict(self.parts)
        parts["records.jsonl"] = b'{ "id": 1, "value": "x" }\n'
        with self.assertRaisesRegex(IntegrityError, "canonical"):
            verify_bundle(self.rewrite(self.refresh(parts)))

    def test_nonobject_record_fails_even_if_claims_are_recomputed(self):
        parts = dict(self.parts)
        parts["records.jsonl"] = b"[1,2]\n"
        with self.assertRaisesRegex(IntegrityError, "record"):
            verify_bundle(self.rewrite(self.refresh(parts)))

    def test_csv_semantic_tampering_fails_after_checksums_updated(self):
        parts = dict(self.parts)
        parts["records.csv"] = b"id,value\n1,changed\n"
        with self.assertRaisesRegex(IntegrityError, "CSV presentation"):
            verify_bundle(self.rewrite(self.refresh(parts)))

    def test_provenance_tampering_detected_after_checksum_update(self):
        parts = dict(self.parts)
        provenance = parse_json(parts["provenance.json"].decode())
        provenance["metadata"] = {"stage": "other"}
        parts["provenance.json"] = (canonical_json(provenance) + "\n").encode()
        manifest = parse_json(parts["manifest.json"].decode())
        manifest["files"]["provenance.json"] = {
            "sha256": hashlib.sha256(parts["provenance.json"]).hexdigest(),
            "bytes": len(parts["provenance.json"]),
        }
        parts["manifest.json"] = (canonical_json(manifest) + "\n").encode()
        with self.assertRaisesRegex(IntegrityError, "Provenance"):
            verify_bundle(self.rewrite(parts))

    def test_manifest_duplicate_keys_and_noncanonical_documents_fail(self):
        for manifest in (b'{"version":1,"version":1}\n', b"{}", b"[]\n", b"\xff\n"):
            parts = {**self.parts, "manifest.json": manifest}
            with self.assertRaises(IntegrityError):
                verify_bundle(self.rewrite(parts))

    def test_missing_extra_and_undeclared_csv_members_fail(self):
        for parts in (
            {key: val for key, val in self.parts.items() if key != "provenance.json"},
            {**self.parts, "extra": b"x"},
        ):
            with self.assertRaises(IntegrityError):
                verify_bundle(self.rewrite(parts))

    def test_limits_apply_before_large_member_read(self):
        for limits in (
            BundleLimits(max_archive_bytes=10),
            BundleLimits(max_member_bytes=10),
            BundleLimits(max_total_bytes=10),
            BundleLimits(max_manifest_bytes=10),
            BundleLimits(max_record_bytes=3),
        ):
            with self.subTest(limits=limits), self.assertRaises(IntegrityError):
                verify_bundle(self.path, limits)

    def test_missing_symlink_and_invalid_zip_have_domain_errors(self):
        with self.assertRaises(NotFoundError):
            verify_bundle(self.root / "missing")
        linked = self.root / "link.zip"
        linked.symlink_to(self.path)
        with self.assertRaises(NotFoundError):
            verify_bundle(linked)
        broken = self.root / "broken.zip"
        broken.write_bytes(b"not a zip")
        with self.assertRaises(IntegrityError):
            verify_bundle(broken)

    def test_empty_bundle_roundtrip(self):
        with Catalog(self.root / "workspace") as catalog:
            dataset = catalog.put("empty", [])
            path = self.root / "empty.zip"
            export_dataset(catalog, dataset.id, path, ExportOptions(include_csv=True))
        self.assertEqual(verify_bundle(path)["rows"], 0)
