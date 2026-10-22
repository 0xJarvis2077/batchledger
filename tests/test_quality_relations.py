"""Relations avoid coercion and expose deterministic failure categories."""

import unittest

from batchledger.quality.relations import CompareCheck
from batchledger.quality.rule_spec import parse_rule


def compare(left, right, operator="eq", **options):
    rule = parse_rule(
        {
            "id": "rel",
            "kind": "compare",
            "field": "a",
            "other": "b",
            "operator": operator,
            **options,
        },
        0,
    )
    return CompareCheck(rule).check({"a": left, "b": right}, 1)


class ComparisonTests(unittest.TestCase):
    def test_each_ordering_operator(self):
        examples = [(1, 2, "lt"), (1, 1, "le"), (2, 1, "gt"), (1, 1, "ge")]
        for left, right, operator in examples:
            with self.subTest(operator=operator):
                self.assertIsNone(compare(left, right, operator))
        for operator in ("lt", "gt"):
            self.assertEqual(compare(1, 1, operator).code, "compare")

    def test_ordering_numbers_and_strings_is_supported(self):
        self.assertIsNone(compare(1, 1.5, "lt"))
        self.assertIsNone(compare("alpha", "beta", "lt"))

    def test_ordering_does_not_coerce_mixed_types(self):
        for left, right in ((True, 2), (1, "2"), ([], []), ({}, {}), (None, 2)):
            with self.subTest(left=left, right=right):
                issue = compare(left, right, "le", ignore_null=False)
                self.assertEqual(issue.code, "compare_type")

    def test_equality_is_canonical_json_not_python_equality(self):
        self.assertEqual(compare(True, 1).code, "compare")
        self.assertEqual(compare(1, 1.0).code, "compare")
        self.assertIsNone(compare({"b": 2, "a": 1}, {"a": 1, "b": 2}))
        self.assertIsNone(compare(None, None, ignore_null=False))

    def test_inequality(self):
        self.assertIsNone(compare(1, 2, "ne"))
        self.assertEqual(compare([1], [1], "ne").code, "compare")

    def test_default_null_policy_skips_incomplete_relations(self):
        self.assertIsNone(compare(None, 1, "lt"))
        rule = parse_rule(
            {
                "id": "r",
                "kind": "compare",
                "field": "a",
                "other": "b",
                "operator": "eq",
            },
            0,
        )
        self.assertIsNone(CompareCheck(rule).check({}, 1))

    def test_explicit_missing_policy_and_severity(self):
        rule = parse_rule(
            {
                "id": "r",
                "kind": "compare",
                "field": "a",
                "other": "b",
                "operator": "eq",
                "ignore_null": False,
                "severity": "warning",
            },
            0,
        )
        issue = CompareCheck(rule).check({"a": 1}, 8)
        self.assertEqual(issue.code, "compare_missing")
        self.assertEqual(issue.row, 8)
        self.assertEqual(issue.severity, "warning")
