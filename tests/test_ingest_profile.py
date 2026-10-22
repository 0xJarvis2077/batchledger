"""Profiles bound memory while distinguishing missing, null and typed values."""

import json
import unittest

from batchledger.ingest import IntakeError, IntakeLimitError
from batchledger.ingest import ProfileOptions, profile_records


class ProfileTests(unittest.TestCase):
    def column(self, records, **options):
        return profile_records(records, ProfileOptions(**options)).columns[0]

    def test_empty_stream_has_no_fields(self):
        self.assertEqual(profile_records([]).to_dict(), {"rows": 0, "columns": []})

    def test_empty_records_count_toward_rows(self):
        self.assertEqual(profile_records([{}, {}]).rows, 2)

    def test_present_null_and_missing_are_independent(self):
        column = self.column([{"a": 1}, {}, {"a": None}])
        self.assertEqual((column.present, column.missing, column.nulls), (2, 1, 1))
        self.assertEqual(dict(column.types), {"integer": 1, "null": 1})

    def test_late_discovered_fields_include_earlier_missing_rows(self):
        profile = profile_records([{}, {}, {"later": 1}])
        self.assertEqual(profile.columns[0].missing, 2)

    def test_boolean_integer_and_number_remain_distinct(self):
        column = self.column([{"a": True}, {"a": 1}, {"a": 1.0}])
        self.assertEqual(dict(column.types), {"boolean": 1, "integer": 1, "number": 1})
        self.assertEqual(column.distinct_count, 3)

    def test_distinct_objects_use_canonical_key_order(self):
        column = self.column([{"a": {"x": 1, "y": 2}}, {"a": {"y": 2, "x": 1}}])
        self.assertEqual(column.distinct_count, 1)

    def test_distinct_arrays_preserve_order(self):
        column = self.column([{"a": [1, 2]}, {"a": [2, 1]}, {"a": [1, 2]}])
        self.assertEqual(column.distinct_count, 2)

    def test_exact_distinct_count_at_capacity(self):
        column = self.column([{"a": 1}, {"a": 2}, {"a": 1}], max_distinct_per_column=2)
        self.assertEqual(column.distinct_count, 2)
        self.assertEqual(column.distinct_lower_bound, 2)

    def test_saturated_distinct_counter_exposes_lower_bound(self):
        column = self.column(
            ({"a": value} for value in range(100)), max_distinct_per_column=2
        )
        self.assertIsNone(column.distinct_count)
        self.assertEqual(column.distinct_lower_bound, 3)
        self.assertEqual(column.present, 100)

    def test_saturated_counter_does_not_hide_invalid_values(self):
        with self.assertRaises(IntakeError):
            self.column(
                [{"a": 1}, {"a": 2}, {"a": float("nan")}], max_distinct_per_column=1
            )

    def test_numeric_range_ignores_boolean_and_strings(self):
        column = self.column(
            [{"a": True}, {"a": "-10"}, {"a": 3}, {"a": 2.5}, {"a": None}]
        )
        self.assertEqual((column.minimum, column.maximum), (2.5, 3))

    def test_string_length_is_unicode_character_count(self):
        column = self.column([{"a": "甲乙"}, {"a": ""}, {"a": "long"}])
        self.assertEqual((column.min_length, column.max_length), (0, 4))

    def test_unobserved_numeric_or_string_statistics_are_null(self):
        column = self.column([{"a": None}, {"a": []}])
        self.assertIsNone(column.minimum)
        self.assertIsNone(column.maximum)
        self.assertIsNone(column.min_length)
        self.assertIsNone(column.max_length)

    def test_columns_and_type_counts_are_sorted_deterministically(self):
        records = [{"z": "1", "a": 2}, {"a": 2.0, "z": None}]
        first = profile_records(records).to_dict()
        second = profile_records(list(reversed(records))).to_dict()
        self.assertEqual(first, second)
        self.assertEqual([column["name"] for column in first["columns"]], ["a", "z"])

    def test_aggregate_report_is_json_serializable(self):
        report = profile_records([{"a": {"nested": [1]}, "b": True}]).to_dict()
        self.assertEqual(json.loads(json.dumps(report)), report)

    def test_report_never_contains_original_text_values(self):
        report = profile_records([{"a": "private-marker"}]).to_dict()
        self.assertNotIn("private-marker", json.dumps(report))

    def test_row_limit_is_inclusive_and_never_truncates(self):
        self.assertEqual(profile_records([{}], ProfileOptions(max_rows=1)).rows, 1)
        with self.assertRaises(IntakeLimitError):
            profile_records([{}, {}], ProfileOptions(max_rows=1))

    def test_total_column_budget_spans_heterogeneous_rows(self):
        with self.assertRaises(IntakeLimitError):
            profile_records([{"a": 1}, {"b": 2}], ProfileOptions(max_columns=1))

    def test_profile_limit_types_are_strict(self):
        for name in ("max_rows", "max_columns", "max_distinct_per_column"):
            for value in (0, -1, True, None, 1.5):
                with (
                    self.subTest(name=name, value=value),
                    self.assertRaises(IntakeError),
                ):
                    ProfileOptions(**{name: value})

    def test_one_shot_iterable_is_consumed_once(self):
        class Once:
            def __init__(self):
                self.used = False

            def __iter__(self):
                if self.used:
                    raise AssertionError("second traversal")
                self.used = True
                yield {"a": 1}
                yield {"a": 2}

        self.assertEqual(profile_records(Once()).rows, 2)
