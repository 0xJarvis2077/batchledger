"""CSV is a declared view with formula handling and nested JSON encoding."""

import csv
import io
import unittest

from batchledger.delivery.csv_view import csv_cell, csv_lines
from batchledger.errors import ValidationError


class CSVViewTests(unittest.TestCase):
    def test_scalar_and_nested_encodings(self):
        examples = [
            (None, ""),
            (True, "true"),
            (False, "false"),
            (2, "2"),
            (-2, "-2"),
            (1.5, "1.5"),
            ([1, 2], "[1,2]"),
            ({"b": 2, "a": 1}, '{"a":1,"b":2}'),
        ]
        for value, expected in examples:
            self.assertEqual(csv_cell(value), expected)

    def test_formula_escape_only_changes_string_views(self):
        for value in ("=1+1", "+call()", "-1", "@x", "  =cmd", "\ttext", "\ntext"):
            self.assertEqual(csv_cell(value), "'" + value)
            self.assertEqual(csv_cell(value, False), value)
        self.assertEqual(csv_cell(-1), "-1")
        self.assertEqual(csv_cell("ordinary"), "ordinary")

    def test_csv_quotes_newlines_commas_quotes_and_unicode(self):
        rows = [{"name": '日本,"quoted"', "value": "line1\nline2"}]
        data = b"".join(csv_lines(rows, ["name", "value"]))
        decoded = list(csv.reader(io.StringIO(data.decode("utf-8"), newline="")))
        self.assertEqual(
            decoded, [["name", "value"], ['日本,"quoted"', "line1\nline2"]]
        )
        self.assertNotIn(b"\r\n", data)

    def test_csv_header_is_formula_escaped_as_well(self):
        data = b"".join(csv_lines([{"=header": 1}], ["=header"]))
        self.assertEqual(data, b"'=header\n1\n")

    def test_missing_column_is_empty_but_unrepresented_column_fails(self):
        self.assertEqual(b"".join(csv_lines([{"a": 1}], ["a", "b"])), b"a,b\n1,\n")
        with self.assertRaises(ValidationError):
            list(csv_lines([{"a": 1, "b": 2}], ["a"]))

    def test_empty_dataset_and_empty_columns_are_defined(self):
        self.assertEqual(b"".join(csv_lines([], [])), b"\n")
        self.assertEqual(b"".join(csv_lines([{}], [])), b"\n\n")
