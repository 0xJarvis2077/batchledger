"""Array documents have explicit allocation bounds and the same record contract."""

import io
from pathlib import Path
import tempfile
import unittest

from batchledger.ingest import IntakeError, IntakeLimitError, ReadOptions, read_records
from batchledger.ingest.json_reader import json_records, validate_record


class JsonArrayTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "batch.json"

    def read(self, content, **options):
        self.path.write_bytes(content.encode("utf8"))
        return list(read_records(self.path, ReadOptions(**options)))

    def test_array_supports_whitespace_and_nested_values(self):
        self.assertEqual(
            self.read('[\n {"a":[1,true,null]},\n {"b":{}}\n]'),
            [{"a": [1, True, None]}, {"b": {}}],
        )

    def test_empty_array_and_bom(self):
        self.assertEqual(self.read("\ufeff[]\n"), [])

    def test_object_document_requires_array_format(self):
        for value in ("{}", "null", "1", '"text"'):
            with self.subTest(value=value), self.assertRaises(IntakeError):
                self.read(value)

    def test_nonobject_member_rejected_with_record_ordinal(self):
        with self.assertRaises(IntakeError) as error:
            self.read("[{},1]")
        self.assertEqual(error.exception.line, 2)

    def test_row_limit_checks_entire_array(self):
        with self.assertRaises(IntakeLimitError):
            self.read("[{},{}]", max_rows=1)
        self.assertEqual(self.read("[{}]", max_rows=1), [{}])

    def test_json_byte_budget_is_separate_from_file_budget(self):
        with self.assertRaises(IntakeLimitError):
            self.read('[{"a":"abc"}]', max_json_bytes=5, max_file_bytes=100)

    def test_json_byte_budget_counts_encoded_unicode(self):
        value = '[{"a":"甲"}]'
        with self.assertRaises(IntakeLimitError):
            self.read(value, max_json_bytes=len(value))
        self.assertEqual(
            self.read(value, max_json_bytes=len(value.encode("utf8"))), [{"a": "甲"}]
        )

    def test_text_stream_direct_caller_is_bounded(self):
        with self.assertRaises(IntakeLimitError):
            list(json_records(io.StringIO("[{}]"), ReadOptions(max_json_bytes=3), "s"))

    def test_document_wrapper_does_not_consume_record_depth_budget(self):
        self.assertEqual(self.read('[{"a":1}]', max_json_depth=1), [{"a": 1}])
        with self.assertRaises(IntakeLimitError):
            self.read('[{"a":{}}]', max_json_depth=1)

    def test_duplicate_keys_and_trailing_documents_fail(self):
        for value in ('[{"a":1,"a":2}]', "[{}] [{}]", "[{}", ""):
            with self.subTest(value=value), self.assertRaises(IntakeError):
                self.read(value)

    def test_validator_rejects_non_json_values_for_direct_callers(self):
        for value in ({1: "x"}, {"a": set()}, {"a": object()}, {"a": float("inf")}):
            with self.subTest(value=value), self.assertRaises(IntakeError):
                validate_record(value, ReadOptions(), "s")

    def test_explicit_format_allows_unknown_suffix(self):
        path = self.path.with_suffix(".data")
        path.write_text('[{"a":1}]', encoding="utf8")
        self.assertEqual(
            list(read_records(path, ReadOptions(format="json"))), [{"a": 1}]
        )

    def test_alternate_text_encoding(self):
        self.path.write_bytes('[{"name":"甲"}]'.encode("utf-16"))
        self.assertEqual(
            list(read_records(self.path, ReadOptions(encoding="utf-16"))),
            [{"name": "甲"}],
        )
