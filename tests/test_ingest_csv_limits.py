"""CSV budgets protect fields, rows, physical lines and source ownership."""

from contextlib import closing
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from batchledger.ingest import IntakeLimitError, ReadOptions, read_records


class CsvLimitTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "batch.csv"

    def read(self, content, **options):
        self.path.write_text(content, encoding="utf8", newline="")
        return list(read_records(self.path, ReadOptions(**options)))

    def test_inclusive_row_budget(self):
        self.assertEqual(len(self.read("id\n1\n2\n", max_rows=2)), 2)
        with self.assertRaises(IntakeLimitError):
            self.read("id\n1\n2\n", max_rows=1)

    def test_blank_skips_do_not_consume_record_budget(self):
        self.assertEqual(self.read("id\n\n1\n", max_rows=1, skip_blank_lines=True),
                         [{"id": "1"}])

    def test_column_limit_applies_to_header_and_rows(self):
        with self.assertRaises(IntakeLimitError):
            self.read("a,b,c\n1,2,3\n", max_columns=2)
        with self.assertRaises(IntakeLimitError):
            self.read("a,b\n1,2,3\n", max_columns=2)

    def test_field_limit_counts_decoded_not_escaped_characters(self):
        self.assertEqual(self.read('a\n""""\n', max_field_chars=1), [{"a": '"'}])
        with self.assertRaises(IntakeLimitError):
            self.read('a\n""""""\n', max_field_chars=1)

    def test_field_limit_covers_multiline_accumulation(self):
        with self.assertRaises(IntakeLimitError):
            self.read('a\n"12\n34"\n', max_field_chars=4)

    def test_large_field_does_not_use_stdlib_global_limit(self):
        content = "x" * 140_000
        self.assertEqual(self.read("a\n" + content, max_field_chars=150_000),
                         [{"a": content}])

    def test_physical_line_limit_includes_newline(self):
        with self.assertRaises(IntakeLimitError):
            self.read("id\n1234\n", max_line_chars=4)

    def test_source_size_limit_is_checked(self):
        with self.assertRaises(IntakeLimitError):
            self.read("a\n1234\n", max_file_bytes=3)

    def test_consumer_cancellation_closes_file(self):
        self.path.write_text("a\n1\n2\n", encoding="utf8")
        raw = io.BytesIO(self.path.read_bytes())
        with patch.object(Path, "open", return_value=raw):
            with closing(read_records(self.path)) as rows:
                self.assertEqual(next(rows), {"a": "1"})
                self.assertFalse(raw.closed)
            self.assertTrue(raw.closed)

    def test_limit_error_closes_file(self):
        self.path.write_text("a\n1\n2\n", encoding="utf8")
        raw = io.BytesIO(self.path.read_bytes())
        with patch.object(Path, "open", return_value=raw):
            with self.assertRaises(IntakeLimitError):
                list(read_records(self.path, ReadOptions(max_rows=1)))
        self.assertTrue(raw.closed)
