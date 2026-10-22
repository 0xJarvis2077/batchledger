"""JSON type policy is independent from Python coercive equality."""

import unittest

from batchledger.quality.values import equal_values, json_type, matches_type


class ValuePolicyTests(unittest.TestCase):
    def test_types(self):
        examples = [
            (None, "null"),
            (True, "boolean"),
            (1, "integer"),
            (1.0, "number"),
            ("1", "string"),
            ([], "array"),
            ({}, "object"),
            (float("nan"), "invalid"),
            ((), "invalid"),
        ]
        for value, expected in examples:
            self.assertEqual(json_type(value), expected)

    def test_integer_subtype_only(self):
        self.assertTrue(matches_type(1, "number"))
        self.assertFalse(matches_type(True, "number"))
        self.assertFalse(matches_type(1.0, "integer"))

    def test_strict_identity(self):
        self.assertFalse(equal_values(True, 1))
        self.assertFalse(equal_values(1, 1.0))
        self.assertTrue(equal_values({"a": 1, "b": 2}, {"b": 2, "a": 1}))
