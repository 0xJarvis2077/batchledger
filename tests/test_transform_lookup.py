"""Lookup is many-to-one, explicit and independent of filesystem access."""

import unittest

from batchledger.errors import ValidationError
from batchledger.transform import TransformPlan, transform_records


class LookupTests(unittest.TestCase):
    def operation(self, **options):
        return dict(
            {
                "op": "lookup",
                "left_keys": ["code"],
                "right_keys": ["id"],
                "records": [{"id": "a", "label": "Alpha"}],
                "select": {"label": "name"},
            },
            **options,
        )

    def execute(self, rows, **options):
        return transform_records(
            rows, TransformPlan.from_dict({"operations": [self.operation(**options)]})
        ).records

    def test_left_join_missing_matches_get_null(self):
        self.assertEqual(
            self.execute([{"code": "a"}, {"code": "b"}]),
            [{"code": "a", "name": "Alpha"}, {"code": "b", "name": None}],
        )

    def test_inner_join_discards_missing_matches(self):
        self.assertEqual(
            self.execute([{"code": "a"}, {"code": "b"}], mode="inner"),
            [{"code": "a", "name": "Alpha"}],
        )

    def test_lookup_does_not_multiply_rows(self):
        self.assertEqual(len(self.execute([{"code": "a"}] * 3)), 3)

    def test_duplicate_reference_keys_fail_before_input(self):
        with self.assertRaisesRegex(ValidationError, "unique"):
            self.execute([], records=[{"id": "a", "label": 1}, {"id": "a", "label": 2}])

    def test_output_collision_is_explicit(self):
        with self.assertRaisesRegex(ValidationError, "overwrite"):
            self.execute([{"code": "a", "name": "original"}])
        self.assertEqual(
            self.execute([{"code": "a", "name": "original"}], overwrite=True)[0][
                "name"
            ],
            "Alpha",
        )

    def test_reference_nested_values_are_independent(self):
        result = self.execute(
            [{"code": "a"}, {"code": "a"}], records=[{"id": "a", "label": []}]
        )
        result[0]["name"].append(1)
        self.assertEqual(result[1]["name"], [])

    def test_missing_reference_fields_rejected(self):
        for records in ([{"label": "missing key"}], [{"id": "a"}]):
            with self.subTest(records=records), self.assertRaises(ValidationError):
                self.execute([], records=records)

    def test_mismatched_or_empty_keys_rejected(self):
        for options in (
            {"left_keys": []},
            {"right_keys": ["a", "b"]},
            {"select": {}},
            {"select": {"a": "x", "b": "x"}},
            {"overwrite": 1},
            {"mode": "outer"},
        ):
            with self.subTest(options=options), self.assertRaises(ValidationError):
                self.execute([], **options)

    def test_no_file_option_is_accepted(self):
        with self.assertRaisesRegex(ValidationError, "unknown"):
            self.execute([], path="secret.json")
