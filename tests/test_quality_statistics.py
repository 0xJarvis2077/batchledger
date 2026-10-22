"""Statistics report bounded coverage honestly, without retaining row values."""

import unittest

from batchledger.quality.statistics import FieldStatistics


class FieldStatisticsTests(unittest.TestCase):
    def test_present_missing_null_and_blank_are_distinct(self):
        stats = FieldStatistics(10)
        for record in ({"a": None}, {"a": " "}, {}, {"a": 4}):
            stats.observe(record)
        field = stats.to_dict()["fields"]["a"]
        self.assertEqual(field["present"], 3)
        self.assertEqual(field["missing"], 1)
        self.assertEqual(field["null"], 1)
        self.assertEqual(field["blank"], 1)
        self.assertEqual(field["types"], {"null": 1, "string": 1, "integer": 1})

    def test_field_discovered_late_counts_previous_missing_rows(self):
        stats = FieldStatistics(10)
        stats.observe({})
        stats.observe({})
        stats.observe({"late": 1})
        self.assertEqual(stats.to_dict()["fields"]["late"]["missing"], 2)

    def test_lengths_support_strings_arrays_and_objects(self):
        stats = FieldStatistics(10)
        for value in ("日本", [1, 2, 3], {}, None, 1):
            stats.observe({"v": value})
        field = stats.to_dict()["fields"]["v"]
        self.assertEqual(field["min_length"], 0)
        self.assertEqual(field["max_length"], 3)

    def test_unknown_fields_have_bounded_tracking_and_explicit_truncation(self):
        stats = FieldStatistics(1)
        stats.observe({"b": 2, "a": 1})
        stats.observe({"c": 3, "b": 2})
        output = stats.to_dict()
        self.assertEqual(list(output["fields"]), ["a"])
        self.assertEqual(output["tracked_fields"], 1)
        self.assertEqual(output["untracked_field_observations"], 3)
        self.assertTrue(output["truncated"])

    def test_disabled_field_tracking_keeps_counts(self):
        stats = FieldStatistics(0)
        stats.observe({"a": "private"})
        self.assertEqual(stats.to_dict()["fields"], {})
        self.assertEqual(stats.to_dict()["untracked_field_observations"], 1)

    def test_summaries_do_not_include_input_values(self):
        stats = FieldStatistics(10)
        stats.observe({"name": "private-value-123"})
        self.assertNotIn("private-value-123", str(stats.to_dict()))

    def test_empty_input_has_empty_summary(self):
        self.assertEqual(
            FieldStatistics(10).to_dict(),
            {
                "fields": {},
                "tracked_fields": 0,
                "untracked_field_observations": 0,
                "truncated": False,
            },
        )
