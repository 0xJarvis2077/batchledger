"""Catalog statistics retain their old shape while proving the observed source."""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from batchledger.cli import main
from batchledger.codec import canonical_json
from batchledger.errors import IntegrityError, ValidationError
from batchledger.ingest import ProfileOptions, infer_schema, profile_records
from batchledger.services.profile import infer_dataset_schema, profile_dataset
from batchledger.storage import Catalog, Workspace


class CatalogProfileTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.workspace = Path(folder.name) / "work"
        Workspace.initialize(self.workspace)
        self.catalog = Catalog(self.workspace)
        self.addCleanup(self.catalog.close)
        self.rows = [{"id": "001", "x": 1}, {"id": "002", "x": None}, {"late": True}]
        self.source = self.catalog.put("input", self.rows)
        self.catalog.aliases.set("current", self.source.id)

    def snapshot(self):
        return list(self.catalog.database.connection.iterdump())

    def invoke(self, *arguments):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = main(["--workspace", str(self.workspace), *arguments])
        return status, out.getvalue(), err.getvalue()

    def test_profiles_and_schema_preserve_fields_and_add_source_evidence(self):
        before = self.snapshot()
        for service, core in (
            (profile_dataset, profile_records),
            (infer_dataset_schema, infer_schema),
        ):
            with self.subTest(service=service.__name__):
                result = service(self.catalog, "current")
                expected = core(self.rows).to_dict()
                self.assertEqual({key: result[key] for key in expected}, expected)
                self.assertTrue(result["complete"])
                self.assertEqual(result["source_id"], self.source.id)
                self.assertEqual(
                    result["source_content_hash"], self.source.content_hash
                )
                self.assertEqual(result["limits"]["max_rows"], 1_000_000)
        self.assertEqual(self.snapshot(), before)

    def test_both_commands_forward_all_budget_flags(self):
        for command in ("profile", "infer-schema"):
            status, out, err = self.invoke(
                command,
                "current",
                "--max-rows",
                "3",
                "--max-columns",
                "3",
                "--max-distinct-per-column",
                "1",
            )
            self.assertEqual((status, err), (0, ""))
            result = json.loads(out)
            self.assertEqual(
                result["limits"],
                {
                    "max_rows": 3,
                    "max_columns": 3,
                    "max_distinct_per_column": 1,
                },
            )
            if command == "profile":
                column = next(c for c in result["columns"] if c["name"] == "id")
                self.assertIsNone(column["distinct_count"])
                self.assertEqual(column["distinct_lower_bound"], 2)
            else:
                field = next(f for f in result["fields"] if f["name"] == "id")
                self.assertEqual(field["types"], ["string"])

    def test_hard_budgets_fail_without_partial_output_or_catalog_writes(self):
        before = self.snapshot()
        for command in ("profile", "infer-schema"):
            for flag, limit in (("--max-rows", "2"), ("--max-columns", "2")):
                with self.subTest(command=command, flag=flag):
                    status, out, err = self.invoke(command, "current", flag, limit)
                    self.assertEqual((status, out), (2, ""))
                    self.assertEqual(json.loads(err)["error"], "intake_limit")
        self.assertEqual(self.snapshot(), before)

    def test_invalid_budget_fails_before_opening_a_workspace(self):
        for flag in ("--max-rows", "--max-columns", "--max-distinct-per-column"):
            for value in ("0", "-1"):
                with patch("batchledger.commands.intake.Catalog") as catalog:
                    status, out, err = self.invoke("profile", "current", flag, value)
                self.assertEqual((status, out), (2, ""))
                self.assertEqual(json.loads(err)["error"], "intake_error")
                catalog.assert_not_called()

    def test_empty_dataset_has_complete_empty_evidence(self):
        empty = self.catalog.put("empty", [])
        profile = profile_dataset(self.catalog, empty.id, ProfileOptions(max_rows=1))
        schema = infer_dataset_schema(self.catalog, empty.id)
        self.assertEqual((profile["rows"], profile["columns"]), (0, []))
        self.assertEqual((schema["rows_observed"], schema["fields"]), (0, []))
        self.assertEqual(
            profile["source_content_hash"], hashlib.sha256(b"").hexdigest()
        )

    def test_missing_null_and_late_fields_are_not_conflated(self):
        profile = profile_dataset(self.catalog, "current")
        columns = {c["name"]: c for c in profile["columns"]}
        self.assertEqual((columns["late"]["missing"], columns["late"]["nulls"]), (2, 0))
        self.assertEqual((columns["x"]["missing"], columns["x"]["nulls"]), (1, 1))

    def test_profile_does_not_disclose_original_string_values(self):
        secret = "synthetic-private-cell-never-returned"
        item = self.catalog.put("sensitive", [{"text": secret}])
        for service in (profile_dataset, infer_dataset_schema):
            self.assertNotIn(secret, canonical_json(service(self.catalog, item.id)))

    def test_corrupt_row_digest_is_rejected_by_both_commands(self):
        self.catalog.database.connection.execute(
            "UPDATE records SET digest=? WHERE dataset_id=?", ("0" * 64, self.source.id)
        )
        for command in ("profile", "infer-schema"):
            status, out, err = self.invoke(command, "current")
            self.assertEqual((status, out), (5, ""))
            self.assertEqual(json.loads(err)["error"], "integrity_error")

    def test_corrupt_snapshot_header_is_rejected(self):
        self.catalog.database.connection.execute(
            "UPDATE datasets SET metadata='{}', row_count=99 WHERE id=?",
            (self.source.id,),
        )
        for service in (profile_dataset, infer_dataset_schema):
            with self.assertRaises(IntegrityError):
                service(self.catalog, self.source.id)

    def test_malformed_or_nonobject_persisted_rows_are_integrity_errors(self):
        for payload in ("{", "[]", "NaN", b"{}", json.dumps({"bad": chr(0xD800)})):
            self.catalog.database.connection.execute(
                "UPDATE records SET payload=? WHERE dataset_id=? AND ordinal=0",
                (payload, self.source.id),
            )
            for command in ("profile", "infer-schema"):
                with self.subTest(payload=payload, command=command):
                    status, out, err = self.invoke(command, "current")
                    self.assertEqual((status, out), (5, ""))
                    self.assertEqual(json.loads(err)["error"], "integrity_error")
            values = self.catalog.records(self.source.id)
            with self.assertRaises(IntegrityError):
                next(values)
            values.close()

    def test_malformed_or_nonobject_metadata_is_an_integrity_error(self):
        for metadata in ("{", "[]", "NaN", b"{}", json.dumps({"bad": chr(0xD800)})):
            self.catalog.database.connection.execute(
                "UPDATE datasets SET metadata=? WHERE id=?", (metadata, self.source.id)
            )
            for command in ("profile", "infer-schema"):
                with self.subTest(metadata=metadata, command=command):
                    status, out, err = self.invoke(command, "current")
                    self.assertEqual((status, out), (5, ""))
                    self.assertEqual(json.loads(err)["error"], "integrity_error")

    def test_invalid_reference_is_still_a_caller_validation_error(self):
        status, out, err = self.invoke("profile", "../invalid-reference")
        self.assertEqual((status, out), (2, ""))
        self.assertEqual(json.loads(err)["error"], "validation_error")

    def test_alias_is_resolved_once_before_streaming(self):
        other = self.catalog.put("new-input", [{"other": 42}])
        records = self.catalog.records

        def repoint(reference):
            self.catalog.aliases.set("current", other.id, expected_revision=1)
            return records(reference)

        with patch.object(self.catalog, "records", side_effect=repoint):
            result = profile_dataset(self.catalog, "current")
        self.assertEqual(result["source_id"], self.source.id)
        self.assertEqual(result["rows"], 3)
        self.assertEqual(self.catalog.resolve("current").id, other.id)

    def test_source_change_after_preflight_cannot_return_a_trusted_report(self):
        records = self.catalog.records

        def corrupt(reference):
            payload = canonical_json({"x": 999})
            self.catalog.database.connection.execute(
                "UPDATE records SET payload=?,digest=? WHERE dataset_id=? AND ordinal=0",
                (payload, hashlib.sha256(payload.encode()).hexdigest(), self.source.id),
            )
            return records(reference)

        with patch.object(self.catalog, "records", side_effect=corrupt):
            with self.assertRaisesRegex(IntegrityError, "no longer matches"):
                profile_dataset(self.catalog, self.source.id)

    def test_budget_failure_closes_the_record_iterator(self):
        records = self.catalog.records
        closed = []

        def tracked(reference):
            try:
                yield from records(reference)
            finally:
                closed.append(True)

        with patch.object(self.catalog, "records", side_effect=tracked):
            with self.assertRaises(ValidationError):
                profile_dataset(self.catalog, "current", ProfileOptions(max_rows=1))
        self.assertEqual(closed, [True])
        self.assertFalse(self.catalog.database.connection.in_transaction)

    def test_invalid_options_are_domain_errors(self):
        with self.assertRaises(ValidationError):
            profile_dataset(self.catalog, "current", {})
