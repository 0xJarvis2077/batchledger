"""Logical capacity accounting is precise, paginated and strictly read-only."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from batchledger.cli import main, parser
from batchledger.codec import canonical_json
from batchledger.errors import ValidationError
from batchledger.storage.catalog import Catalog
from batchledger.storage.workspace import Workspace


class StorageUsageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.workspace = Path(folder.name) / "workspace"
        Workspace.initialize(self.workspace)
        self.catalog = Catalog(self.workspace)
        self.addCleanup(self.catalog.close)

    def test_empty_catalog_has_zero_totals_and_no_page(self):
        self.assertEqual(
            self.catalog.usage(),
            {
                "scope": "logical_dataset_payload",
                "totals": {
                    "datasets": 0,
                    "records": 0,
                    "record_bytes": 0,
                    "metadata_bytes": 0,
                },
                "datasets": [],
                "has_more": False,
                "next_after": None,
            },
        )

    def test_unicode_records_and_metadata_are_counted_as_utf8_bytes(self):
        records = [{"text": "東京🌱", "nested": [None, True, 3]}, {"text": "é"}]
        metadata = {"description": "合成記録"}
        item = self.catalog.put("sample", records, metadata)
        expected_records = sum(
            len(canonical_json(record).encode("utf-8")) + 1 for record in records
        )
        expected_metadata = len(canonical_json(metadata).encode("utf-8"))
        report = self.catalog.usage()
        self.assertEqual(
            report["totals"],
            {
                "datasets": 1,
                "records": 2,
                "record_bytes": expected_records,
                "metadata_bytes": expected_metadata,
            },
        )
        self.assertEqual(
            report["datasets"],
            [
                {
                    "id": item.id,
                    "name": "sample",
                    "records": 2,
                    "record_bytes": expected_records,
                    "metadata_bytes": expected_metadata,
                }
            ],
        )
        self.assertNotIn("東京", canonical_json(report))
        self.assertNotIn("合成記録", canonical_json(report))

    def test_empty_dataset_and_duplicate_rows_in_other_snapshots_count_separately(self):
        empty = self.catalog.put("empty", [])
        self.catalog.put("first", [{}])
        self.catalog.put("second", [{}])
        report = self.catalog.usage()
        self.assertEqual(
            report["totals"],
            {"datasets": 3, "records": 2, "record_bytes": 6, "metadata_bytes": 6},
        )
        entry = next(item for item in report["datasets"] if item["id"] == empty.id)
        self.assertEqual(
            entry,
            {
                "id": empty.id,
                "name": "empty",
                "records": 0,
                "record_bytes": 0,
                "metadata_bytes": 2,
            },
        )

    def test_pages_are_ordered_and_totals_always_cover_the_complete_catalog(self):
        items = [
            self.catalog.put("sample", [{"number": number}]) for number in range(3)
        ]
        identifiers = sorted(item.id for item in items)
        first = self.catalog.usage(limit=2)
        self.assertEqual([item["id"] for item in first["datasets"]], identifiers[:2])
        self.assertTrue(first["has_more"])
        self.assertEqual(first["next_after"], identifiers[1])
        last = self.catalog.usage(after=first["next_after"], limit=1)
        self.assertEqual([item["id"] for item in last["datasets"]], identifiers[2:])
        self.assertFalse(last["has_more"])
        self.assertIsNone(last["next_after"])
        self.assertEqual(last["totals"], first["totals"])
        exhausted = self.catalog.usage(after=identifiers[-1])
        self.assertEqual(exhausted["datasets"], [])
        self.assertFalse(exhausted["has_more"])
        self.assertIsNone(exhausted["next_after"])
        self.assertEqual(exhausted["totals"], first["totals"])

    def test_exactly_full_page_and_nonexistent_cursor_need_no_continuation(self):
        item = self.catalog.put("sample", [{}])
        report = self.catalog.usage(after="0" * 64, limit=1)
        self.assertEqual(report["datasets"][0]["id"], item.id)
        self.assertFalse(report["has_more"])
        self.assertIsNone(report["next_after"])
        self.assertEqual(self.catalog.usage(after="f" * 64)["datasets"], [])
        self.assertEqual(len(self.catalog.usage(limit=1000)["datasets"]), 1)

    def test_counts_actual_records_instead_of_trusting_declared_row_count(self):
        self.catalog.put("sample", [{}])
        self.catalog.database.connection.execute("UPDATE datasets SET row_count=999")
        report = self.catalog.usage()
        self.assertEqual(report["totals"]["records"], 1)
        self.assertEqual(report["datasets"][0]["records"], 1)
        self.assertEqual(report["totals"]["record_bytes"], 3)

    def test_invalid_cursor_and_limit_values_are_validation_errors(self):
        for cursor in (None, False, 0, [], "x", "a" * 63, "A" * 64, "g" * 64):
            with self.subTest(cursor=cursor), self.assertRaises(ValidationError):
                self.catalog.usage(after=cursor)
        for limit in (0, -1, 1001, True, 1.0, "2", None):
            with self.subTest(limit=limit), self.assertRaises(ValidationError):
                self.catalog.usage(limit=limit)

    def test_usage_succeeds_when_sqlite_authorizer_denies_all_writes(self):
        item = self.catalog.put("sample", [{"number": 1}])
        self.catalog.aliases.set("current", item.id)
        connection = self.catalog.database.connection
        before = list(connection.iterdump())
        changes = connection.total_changes
        forbidden = {
            sqlite3.SQLITE_INSERT,
            sqlite3.SQLITE_UPDATE,
            sqlite3.SQLITE_DELETE,
            sqlite3.SQLITE_CREATE_TABLE,
            sqlite3.SQLITE_DROP_TABLE,
            sqlite3.SQLITE_CREATE_INDEX,
            sqlite3.SQLITE_DROP_INDEX,
            sqlite3.SQLITE_ALTER_TABLE,
            sqlite3.SQLITE_ATTACH,
            sqlite3.SQLITE_DETACH,
        }
        attempted_writes = []

        def authorize(action, first, second, database, trigger):
            if action in forbidden:
                attempted_writes.append(action)
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        connection.set_authorizer(authorize)
        try:
            self.assertEqual(self.catalog.usage(limit=1)["totals"]["datasets"], 1)
            self.assertEqual(self.catalog.usage(after=item.id)["datasets"], [])
        finally:
            connection.set_authorizer(None)
        self.assertEqual(attempted_writes, [])
        self.assertEqual(connection.total_changes, changes)
        self.assertEqual(list(connection.iterdump()), before)

    def test_totals_and_page_share_a_snapshot_during_concurrent_publication(self):
        original = self.catalog.put("original", [{}])
        with Catalog(self.workspace) as writer:
            published = []
            failures = []

            def publish_between_totals_and_page(statement):
                if "FROM datasets AS d" in statement and not published:
                    published.append(True)
                    try:
                        writer.put("concurrent", [{"text": "新規"}])
                    except Exception as exc:
                        failures.append(exc)

            connection = self.catalog.database.connection
            connection.set_trace_callback(publish_between_totals_and_page)
            try:
                report = self.catalog.usage(limit=1)
            finally:
                connection.set_trace_callback(None)
        self.assertEqual(published, [True])
        self.assertEqual(failures, [])
        self.assertEqual(report["totals"]["datasets"], 1)
        self.assertEqual([item["id"] for item in report["datasets"]], [original.id])
        self.assertFalse(report["has_more"])
        later = self.catalog.usage(limit=1)
        self.assertEqual(later["totals"]["datasets"], 2)
        self.assertTrue(later["has_more"])


class StorageUsageCommandTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.workspace = Path(folder.name) / "workspace"
        Workspace.initialize(self.workspace)

    def invoke(self, *arguments, workspace=None):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            status = main(["--workspace", str(workspace or self.workspace), *arguments])
        return status, output.getvalue(), errors.getvalue()

    def test_cli_defaults_and_empty_report(self):
        args = parser().parse_args(["storage-usage"])
        self.assertEqual((args.after, args.limit), ("", 100))
        status, output, errors = self.invoke("storage-usage")
        self.assertEqual((status, errors), (0, ""))
        value = json.loads(output)
        self.assertEqual(value["totals"]["datasets"], 0)
        self.assertEqual(value["datasets"], [])
        self.assertFalse(value["has_more"])

    def test_cli_pages_data_without_changing_catalog_or_audit(self):
        with Catalog(self.workspace) as catalog:
            identifiers = sorted(
                catalog.put("sample", [{"number": number}]).id for number in range(2)
            )
            before = list(catalog.database.connection.iterdump())
        status, output, errors = self.invoke("storage-usage", "--limit", "1")
        self.assertEqual((status, errors), (0, ""))
        first = json.loads(output)
        self.assertEqual(first["next_after"], identifiers[0])
        self.assertTrue(first["has_more"])
        status, output, errors = self.invoke(
            "storage-usage", "--after", first["next_after"], "--limit", "1"
        )
        self.assertEqual((status, errors), (0, ""))
        last = json.loads(output)
        self.assertEqual(last["datasets"][0]["id"], identifiers[1])
        self.assertIsNone(last["next_after"])
        self.assertEqual(last["totals"], first["totals"])
        with Catalog(self.workspace) as catalog:
            self.assertEqual(list(catalog.database.connection.iterdump()), before)

    def test_cli_invalid_arguments_produce_structured_errors(self):
        for arguments in (
            ("--after", "invalid"),
            ("--after", "A" * 64),
            ("--limit", "0"),
            ("--limit", "1001"),
        ):
            with self.subTest(arguments=arguments):
                status, output, errors = self.invoke("storage-usage", *arguments)
                self.assertEqual((status, output), (2, ""))
                self.assertEqual(json.loads(errors)["error"], "validation_error")

    def test_missing_workspace_is_not_initialized(self):
        absent = self.workspace.parent / "absent"
        status, output, errors = self.invoke("storage-usage", workspace=absent)
        self.assertEqual((status, output), (3, ""))
        self.assertEqual(json.loads(errors)["error"], "not_found")
        self.assertFalse(absent.exists())

    def test_help_explains_scope_and_cursor(self):
        output = io.StringIO()
        with redirect_stdout(output), self.assertRaises(SystemExit) as raised:
            main(["storage-usage", "--help"])
        self.assertEqual(raised.exception.code, 0)
        for text in ("logical", "--after", "--limit", "1-1000"):
            self.assertIn(text, output.getvalue())
