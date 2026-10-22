"""Explicit bundle limits reject invalid or ambiguous presentation options."""

import unittest

from batchledger.delivery import BundleLimits, ExportOptions
from batchledger.errors import ValidationError


class DeliveryOptionTests(unittest.TestCase):
    def test_defaults_do_not_include_csv(self):
        options = ExportOptions()
        self.assertEqual(
            options.to_dict(),
            {"csv": False, "csv_columns": None, "formula_escape": True},
        )

    def test_explicit_column_order_is_preserved(self):
        options = ExportOptions(include_csv=True, csv_columns=("b", "a"))
        self.assertEqual(options.csv_columns, ("b", "a"))

    def test_csv_flag_types_and_columns_checked(self):
        for options in (
            {"include_csv": 1},
            {"formula_escape": "yes"},
            {"csv_columns": ("a",)},
            {"include_csv": True, "csv_columns": ["a"]},
            {"include_csv": True, "csv_columns": ("a", "a")},
            {"include_csv": True, "csv_columns": ("",)},
        ):
            with self.subTest(options=options), self.assertRaises(ValidationError):
                ExportOptions(**options)

    def test_limits_must_be_positive_integers(self):
        for name in BundleLimits.__dataclass_fields__:
            for value in (0, -1, True, 1.2):
                with (
                    self.subTest(name=name, value=value),
                    self.assertRaises(ValidationError),
                ):
                    BundleLimits(**{name: value})
