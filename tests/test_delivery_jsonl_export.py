"""Complete typed interchange with atomic publication and no pagination surprises."""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from batchledger.cli import main
from batchledger.codec import canonical_json
from batchledger.delivery import JsonlLimits, export_dataset, export_jsonl
from batchledger.errors import ConflictError, IntegrityError, ValidationError
from batchledger.services.intake import import_source
from batchledger.storage import Catalog, Workspace


class JsonlExportTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.workspace = self.root / "workspace"
        Workspace.initialize(self.workspace)
        self.catalog = Catalog(self.workspace)
        self.addCleanup(self.catalog.close)
        self.rows = [
            {"id": "001", "text": "中\n文", "value": {"nested": [None, True, 2.5]}},
            {"id": "002", "formula": "=1+1", "": 0},
        ]
        self.dataset = self.catalog.put("typed", self.rows)
        self.destination = self.root / "output.jsonl"

    def assert_no_output(self):
        self.assertFalse(self.destination.exists())
        self.assertEqual(list(self.root.glob(".batchledger-*")), [])

    def test_canonical_bytes_preserve_types_and_roundtrip_through_ingest(self):
        before = list(self.catalog.database.connection.iterdump())
        result = export_jsonl(self.catalog, self.dataset.id, self.destination)
        expected = "".join(canonical_json(row) + "\n" for row in self.rows).encode(
            "utf-8"
        )
        self.assertEqual(self.destination.read_bytes(), expected)
        self.assertEqual(result["sha256"], self.dataset.content_hash)
        self.assertEqual(result["bytes"], len(expected))
        self.assertEqual(result["rows"], 2)
        self.assertEqual(result["format"], "jsonl")
        self.assertEqual(list(self.catalog.database.connection.iterdump()), before)
        restored = import_source(self.catalog, "roundtrip", self.destination)
        self.assertEqual(restored.content_hash, self.dataset.content_hash)
        self.assertEqual(list(self.catalog.records(restored.id)), self.rows)

    def test_export_includes_every_row_beyond_cli_page_size(self):
        dataset = self.catalog.put("many", ({"id": index} for index in range(1201)))
        result = export_jsonl(self.catalog, dataset.id, self.destination)
        self.assertEqual(result["rows"], 1201)
        self.assertEqual(len(self.destination.read_bytes().splitlines()), 1201)

    def test_standalone_bytes_match_bundle_member_and_repeat_exports(self):
        bundle = self.root / "delivery.zip"
        second = self.root / "another" / "copy.jsonl"
        export_dataset(self.catalog, self.dataset.id, bundle)
        export_jsonl(self.catalog, self.dataset.id, self.destination)
        export_jsonl(self.catalog, self.dataset.id, second)
        with zipfile.ZipFile(bundle) as archive:
            self.assertEqual(
                archive.read("records.jsonl"), self.destination.read_bytes()
            )
        self.assertEqual(second.read_bytes(), self.destination.read_bytes())

    def test_alias_is_pinned_even_if_retargeted_before_reading_records(self):
        self.catalog.aliases.set("latest", self.dataset.id)
        replacement = self.catalog.put("other", [{"id": "changed"}])
        original = self.catalog.datasets.verify

        def retarget(identifier):
            self.catalog.aliases.set("latest", replacement.id, expected_revision=1)
            return original(identifier)

        with patch.object(self.catalog.datasets, "verify", side_effect=retarget):
            result = export_jsonl(self.catalog, "latest", self.destination)
        self.assertEqual(result["dataset_id"], self.dataset.id)
        self.assertEqual(
            [json.loads(line) for line in self.destination.read_text().splitlines()],
            self.rows,
        )

    def test_empty_dataset_exports_zero_bytes_with_empty_sha256(self):
        empty = self.catalog.put("empty", [])
        result = export_jsonl(self.catalog, empty.id, self.destination)
        self.assertEqual(self.destination.read_bytes(), b"")
        self.assertEqual(result["bytes"], 0)
        self.assertEqual(result["rows"], 0)
        self.assertEqual(result["sha256"], hashlib.sha256(b"").hexdigest())

    def test_existing_file_and_dangling_symlink_are_never_overwritten(self):
        self.destination.write_bytes(b"keep")
        with self.assertRaises(ConflictError):
            export_jsonl(self.catalog, self.dataset.id, self.destination)
        self.assertEqual(self.destination.read_bytes(), b"keep")
        self.destination.unlink()
        self.destination.symlink_to(self.root / "missing")
        with self.assertRaises(ConflictError):
            export_jsonl(self.catalog, self.dataset.id, self.destination)
        self.assertTrue(self.destination.is_symlink())

    def test_concurrent_publication_preserves_the_other_writer(self):
        link = os.link

        def race(source, destination):
            Path(destination).write_bytes(b"winner")
            return link(source, destination)

        with patch("batchledger.storage.atomic.os.link", side_effect=race):
            with self.assertRaises(ConflictError):
                export_jsonl(self.catalog, self.dataset.id, self.destination)
        self.assertEqual(self.destination.read_bytes(), b"winner")
        self.assertEqual(list(self.root.glob(".batchledger-*")), [])

    def test_each_limit_aborts_without_a_visible_partial_file(self):
        for limits in (
            JsonlLimits(max_bytes=1),
            JsonlLimits(max_record_bytes=1),
            JsonlLimits(max_rows=1),
        ):
            with self.subTest(limits=limits), self.assertRaises(ValidationError):
                export_jsonl(self.catalog, self.dataset.id, self.destination, limits)
            self.assert_no_output()

    def test_exact_byte_record_and_row_boundaries_are_allowed(self):
        sizes = [len(canonical_json(row).encode("utf-8")) for row in self.rows]
        result = export_jsonl(
            self.catalog,
            self.dataset.id,
            self.destination,
            JsonlLimits(sum(sizes) + 2, max(sizes), 2),
        )
        self.assertEqual(result["bytes"], sum(sizes) + 2)

    def test_invalid_limits_fail_before_source_or_destination_access(self):
        for limits in (False, {}, []):
            with self.subTest(limits=limits), self.assertRaises(ValidationError):
                export_jsonl(self.catalog, "missing", self.destination, limits)
        for field in ("max_bytes", "max_record_bytes", "max_rows"):
            for value in (0, -1, True, 1.5):
                with (
                    self.subTest(field=field, value=value),
                    self.assertRaises(ValidationError),
                ):
                    JsonlLimits(**{field: value})
        self.assert_no_output()

    def test_tampered_stored_hashes_are_detected_before_publication(self):
        self.catalog.database.connection.execute(
            "UPDATE records SET digest='bad' WHERE dataset_id=?", (self.dataset.id,)
        )
        with self.assertRaises(IntegrityError):
            export_jsonl(self.catalog, self.dataset.id, self.destination)
        self.assert_no_output()

    def test_actual_stream_is_rechecked_and_closed_after_failure(self):
        closed = []

        def changed(*args, **kwargs):
            try:
                yield {"id": "replaced"}
            finally:
                closed.append(True)

        with patch.object(self.catalog, "records", side_effect=changed):
            with self.assertRaises(IntegrityError):
                export_jsonl(self.catalog, self.dataset.id, self.destination)
        self.assertEqual(closed, [True])
        self.assert_no_output()

    def test_interruption_and_disk_failure_never_publish_partial_output(self):
        def interrupted(*args):
            yield self.rows[0]
            raise KeyboardInterrupt()

        with patch.object(self.catalog, "records", side_effect=interrupted):
            with self.assertRaises(KeyboardInterrupt):
                export_jsonl(self.catalog, self.dataset.id, self.destination)
        self.assert_no_output()
        with patch(
            "batchledger.storage.atomic.os.fsync", side_effect=OSError("disk failure")
        ):
            with self.assertRaises(OSError):
                export_jsonl(self.catalog, self.dataset.id, self.destination)
        self.assert_no_output()

    def test_cli_separates_metadata_from_file_contents(self):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            status = main(
                [
                    "--workspace",
                    str(self.workspace),
                    "export-jsonl",
                    self.dataset.id,
                    str(self.destination),
                    "--max-rows",
                    "2",
                ]
            )
        self.assertEqual((status, errors.getvalue()), (0, ""))
        self.assertEqual(
            json.loads(output.getvalue())["sha256"], self.dataset.content_hash
        )
        self.assertEqual(len(self.destination.read_bytes().splitlines()), 2)
