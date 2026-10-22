"""Streaming JSONL accepts finite objects and reports physical source locations."""

from contextlib import closing
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from batchledger.ingest import IntakeError, IntakeLimitError, ReadOptions, read_records


class JsonlTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "batch.jsonl"

    def read(self, content, **options):
        self.path.write_text(content, encoding="utf8", newline="")
        return list(read_records(self.path, ReadOptions(**options)))

    def test_typed_values_are_preserved(self):
        value = '{"id":1,"active":true,"empty":null,"nested":[{"x":2.5}]}\n'
        self.assertEqual(self.read(value), [{"id": 1, "active": True, "empty": None,
                                            "nested": [{"x": 2.5}]}])

    def test_empty_objects_and_empty_dataset(self):
        self.assertEqual(self.read("{}\n{}"), [{}, {}])
        self.assertEqual(self.read(""), [])

    def test_bom_and_crlf(self):
        self.assertEqual(self.read('\ufeff{"name":"甲"}\r\n'), [{"name": "甲"}])

    def test_scalar_and_array_records_are_rejected(self):
        for value in ('1', 'null', 'true', '"text"', '[]'):
            with self.subTest(value=value), self.assertRaises(IntakeError):
                self.read(value)

    def test_duplicate_nested_keys_are_rejected(self):
        for value in ('{"a":1,"a":2}', '{"a":{"b":1,"b":2}}'):
            with self.subTest(value=value), self.assertRaises(IntakeError):
                self.read(value)

    def test_nonfinite_literals_and_numeric_overflow_are_rejected(self):
        for value in ('NaN', 'Infinity', '-Infinity', '1e9999'):
            with self.subTest(value=value), self.assertRaises(IntakeError):
                self.read('{"number":' + value + '}')

    def test_malformed_lines_include_source_and_line(self):
        with self.assertRaises(IntakeError) as error:
            self.read('{}\n{"unclosed":\n')
        self.assertEqual(error.exception.line, 2)
        self.assertEqual(error.exception.source, "batch.jsonl")

    def test_error_does_not_echo_sensitive_cell(self):
        with self.assertRaises(IntakeError) as error:
            self.read('{"name":"private-marker", bad}')
        self.assertNotIn("private-marker", str(error.exception))

    def test_blank_lines_require_explicit_choice(self):
        with self.assertRaises(IntakeError):
            self.read('{}\n \n{}\n')
        self.assertEqual(self.read('{}\n \n{}\n', skip_blank_lines=True), [{}, {}])

    def test_row_budget_counts_objects_not_skipped_lines(self):
        self.assertEqual(self.read('\n{}\n', max_rows=1, skip_blank_lines=True), [{}])
        with self.assertRaises(IntakeLimitError):
            self.read('{}\n{}', max_rows=1)

    def test_nested_strings_and_braces_do_not_confuse_depth(self):
        self.assertEqual(self.read('{"value":"[[[{{{\\\""}', max_json_depth=1),
                         [{"value": '[[[{{{"'}])

    def test_depth_is_bounded_before_json_parser(self):
        with self.assertRaises(IntakeLimitError):
            self.read('{"a":{"b":1}}', max_json_depth=1)
        self.assertEqual(self.read('{"a":{"b":1}}', max_json_depth=2),
                         [{"a": {"b": 1}}])

    def test_large_nesting_never_leaks_recursion_error(self):
        with self.assertRaises(IntakeLimitError):
            self.read('{"a":' + '[' * 500 + '1' + ']' * 500 + '}')

    def test_column_key_and_value_limits(self):
        cases = [('{"a":1,"b":2}', {"max_columns": 1}),
                 ('{"long":1}', {"max_field_chars": 3}),
                 ('{"a":"long"}', {"max_field_chars": 3}),
                 ('{"a":{"b":1,"c":2}}', {"max_columns": 1})]
        for content, options in cases:
            with self.subTest(content=content), self.assertRaises(IntakeLimitError):
                self.read(content, **options)

    def test_physical_line_is_bounded(self):
        with self.assertRaises(IntakeLimitError):
            self.read('{"a":"long"}', max_line_chars=5)

    def test_newline_within_record_must_be_escaped(self):
        self.assertEqual(self.read('{"a":"first\\nsecond"}'),
                         [{"a": "first\nsecond"}])
        with self.assertRaises(IntakeError):
            self.read('{"a":"first\nsecond"}')

    def test_generator_close_releases_underlying_file(self):
        self.path.write_text('{}\n{}\n', encoding="utf8")
        stream = io.BytesIO(self.path.read_bytes())
        with patch.object(Path, "open", return_value=stream):
            with closing(read_records(self.path)) as rows:
                self.assertEqual(next(rows), {})
            self.assertTrue(stream.closed)

    def test_lazy_iteration_defers_later_record_errors(self):
        self.path.write_text('{}\ninvalid', encoding="utf8")
        with closing(read_records(self.path)) as rows:
            self.assertEqual(next(rows), {})
            with self.assertRaises(IntakeError):
                next(rows)
