"""Casts accept intentional representations and never truncate silently."""

import unittest

from batchledger.errors import ValidationError
from batchledger.transform import TransformPlan, transform_records
from batchledger.transform.conversion import convert


class ConversionTests(unittest.TestCase):
    def test_supported_scalar_representations(self):
        cases = [
            ("10", "integer", 10),
            ("-12", "integer", -12),
            (10, "integer", 10),
            ("1.5e2", "number", 150.0),
            (".5", "number", 0.5),
            (10, "number", 10.0),
            ("true", "boolean", True),
            ("false", "boolean", False),
            (False, "boolean", False),
            (True, "string", "true"),
            (10, "string", "10"),
            (1.25, "string", "1.25"),
            ("hello", "string", "hello"),
            ("2024-02-29", "date", "2024-02-29"),
            ('{"a":1}', "json", {"a": 1}),
            ("null", "json", None),
        ]
        for value, target, expected in cases:
            with self.subTest(value=value, target=target):
                self.assertEqual(convert(value, target), expected)

    def test_unsafe_or_ambiguous_casts_fail(self):
        cases = [
            (True, "integer"),
            (1.2, "integer"),
            ("1.0", "integer"),
            (" 1 ", "integer"),
            ("1e3", "integer"),
            ("NaN", "number"),
            ("1e999", "number"),
            (True, "number"),
            ("yes", "boolean"),
            ("TRUE", "boolean"),
            (1, "boolean"),
            ([], "string"),
            ({}, "string"),
            ("2023-02-29", "date"),
            ("20240101", "date"),
            ("2024-01-01T12:00:00", "datetime"),
            ("2024-01-01 12:00:00Z", "datetime"),
            ("bad", "datetime"),
            ("NaN", "json"),
            ({}, "json"),
            (1, "unknown"),
        ]
        for value, target in cases:
            with (
                self.subTest(value=value, target=target),
                self.assertRaises(ValidationError),
            ):
                convert(value, target)

    def test_timezone_is_retained(self):
        self.assertEqual(
            convert("2024-01-01T12:30:00Z", "datetime"), "2024-01-01T12:30:00+00:00"
        )
        self.assertEqual(
            convert("2024-01-01T12:30:00+09:00", "datetime"),
            "2024-01-01T12:30:00+09:00",
        )

    def execute(self, record, **options):
        operation = dict(op="cast", field="value", to="integer", **options)
        return transform_records(
            [record], TransformPlan.from_dict({"operations": [operation]})
        ).records[0]

    def test_explicit_target_preserves_original(self):
        self.assertEqual(
            self.execute({"value": "12"}, target="parsed"),
            {"value": "12", "parsed": 12},
        )

    def test_explicit_target_requires_overwrite_opt_in(self):
        with self.assertRaisesRegex(ValidationError, "overwrite"):
            self.execute({"value": "12", "parsed": 0}, target="parsed")
        self.assertEqual(
            self.execute({"value": "12", "parsed": 0}, target="parsed", overwrite=True)[
                "parsed"
            ],
            12,
        )

    def test_null_policy(self):
        self.assertIsNone(self.execute({"value": None})["value"])
        with self.assertRaises(ValidationError):
            self.execute({"value": None}, allow_null=False)

    def test_null_on_bad_value_is_explicit(self):
        self.assertIsNone(self.execute({"value": "bad"}, on_error="null")["value"])
        with self.assertRaises(ValidationError):
            self.execute({"value": "bad"})

    def test_missing_field_is_not_swallowed(self):
        with self.assertRaisesRegex(ValidationError, "Missing"):
            self.execute({}, on_error="null")

    def test_invalid_options_fail_before_rows(self):
        for options in (
            {"overwrite": "yes"},
            {"allow_null": 1},
            {"on_error": "skip"},
            {"target": ""},
            {"extra": 1},
        ):
            with self.subTest(options=options), self.assertRaises(ValidationError):
                self.execute({"value": "1"}, **options)
