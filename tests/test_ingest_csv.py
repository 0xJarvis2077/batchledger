"""CSV values stay exact while structure is validated before records escape."""

import csv
import io
from pathlib import Path
import tempfile
import unittest

from batchledger.ingest import IntakeError, ReadOptions, read_records


class CsvTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "batch.csv"

    def read(self, content, **options):
        self.path.write_bytes(content.encode("utf8"))
        return list(read_records(self.path, ReadOptions(**options)))

    def test_cells_remain_strings(self):
        self.assertEqual(self.read("code,active,amount\n001,true,1.00\n"),
                         [{"code": "001", "active": "true", "amount": "1.00"}])

    def test_unicode_header_and_empty_cell(self):
        self.assertEqual(self.read("名称,描述\n合成样本,\n"),
                         [{"名称": "合成样本", "描述": ""}])

    def test_bom_is_not_part_of_first_header(self):
        self.assertEqual(self.read("\ufeffid,name\n1,A\n"),
                         [{"id": "1", "name": "A"}])

    def test_explicit_utf8_also_removes_initial_bom(self):
        self.assertEqual(self.read("\ufeffid\n1\n", encoding="utf8"), [{"id": "1"}])

    def test_multiline_cell_preserves_crlf(self):
        self.assertEqual(self.read('id,note\r\n1,"a\r\nb"\r\n'),
                         [{"id": "1", "note": "a\r\nb"}])

    def test_escaped_quotes_and_delimiters(self):
        self.assertEqual(self.read('id,note\n1,"a,""b"""\n'),
                         [{"id": "1", "note": 'a,"b"'}])

    def test_custom_delimiter(self):
        self.assertEqual(self.read("id;name\n1;A\n", delimiter=";"),
                         [{"id": "1", "name": "A"}])

    def test_header_only_is_valid_empty_dataset(self):
        self.assertEqual(self.read("id,name"), [])

    def test_final_newline_is_optional(self):
        self.assertEqual(self.read("id\n1"), [{"id": "1"}])

    def test_quoted_empty_cell_is_a_real_row(self):
        self.assertEqual(self.read('id\n""\n'), [{"id": ""}])

    def test_repeated_header_is_not_silently_overwritten(self):
        with self.assertRaisesRegex(IntakeError, "unique"):
            self.read("id,id\n1,2\n")

    def test_empty_headers_are_rejected(self):
        for content in (",name\n1,A\n", "id,  \n1,A\n", '"",name\n1,A\n'):
            with self.subTest(content=content), self.assertRaisesRegex(IntakeError,
                                                                      "nonempty"):
                self.read(content)

    def test_width_mismatch_has_line_and_expected_count(self):
        for row in ("1", "1,2,3"):
            with self.subTest(row=row), self.assertRaises(IntakeError) as error:
                self.read("a,b\n" + row + "\n")
            self.assertEqual(error.exception.line, 2)
            self.assertIn("expected 2", str(error.exception))

    def test_bad_quotes_are_not_repaired(self):
        for row in ('a"b', '"a"b', '"unterminated'):
            with self.subTest(row=row), self.assertRaises(IntakeError):
                self.read("id\n" + row)

    def test_blank_rows_require_explicit_policy(self):
        with self.assertRaisesRegex(IntakeError, "blank"):
            self.read("id\n\n1\n")
        self.assertEqual(self.read("\nid\n\n1\n\n", skip_blank_lines=True),
                         [{"id": "1"}])

    def test_empty_source_has_no_schema(self):
        for content in ("", "\n\n"):
            with self.subTest(content=content), self.assertRaises(IntakeError):
                self.read(content, skip_blank_lines=True)

    def test_header_names_are_not_silently_normalized(self):
        self.assertEqual(self.read(" id ,ID\n1,2\n"), [{" id ": "1", "ID": "2"}])

    def test_standard_writer_roundtrip(self):
        rows = [["a", "b", "c"], ["", "a,b", 'say "hello"'],
                ["é", "two\nlines", "end"], ["tab\t", "space ", "001"]]
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerows(rows)
        expected = [dict(zip(rows[0], values)) for values in rows[1:]]
        self.assertEqual(self.read(output.getvalue()), expected)

    def test_cr_only_line_endings(self):
        self.assertEqual(self.read("id,name\r1,A\r"), [{"id": "1", "name": "A"}])

    def test_multiline_error_points_to_logical_record_start(self):
        with self.assertRaises(IntakeError) as error:
            self.read('a,b\n"first\nsecond",x,y\n')
        self.assertEqual(error.exception.line, 2)
