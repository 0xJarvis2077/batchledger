"""Row rules distinguish absent, null, blank, numeric and boolean values."""

import unittest

from batchledger.quality.field_rules import FieldCheck
from batchledger.quality.rule_spec import parse_rule


def check(kind, record, **options):
    rule = parse_rule({"id": "r", "kind": kind, "field": "v", **options}, 0)
    return FieldCheck(rule).check(record, 3)


class FieldRuleTests(unittest.TestCase):
    def test_required_differentiates_missing_null_and_blank(self):
        cases = [
            ({}, "required"),
            ({"v": None}, "required_null"),
            ({"v": " \t"}, "required_blank"),
        ]
        for record, code in cases:
            with self.subTest(record=record):
                self.assertEqual(check("required", record).code, code)

    def test_required_accepts_false_zero_and_empty_containers(self):
        for value in (False, 0, [], {}, "a"):
            self.assertIsNone(check("required", {"v": value}))

    def test_required_options_are_independent(self):
        self.assertIsNone(check("required", {"v": None}, allow_null=True))
        self.assertIsNone(check("required", {"v": ""}, allow_blank=True))
        self.assertIsNotNone(check("required", {}, allow_null=True, allow_blank=True))

    def test_optional_fields_are_not_implicitly_required(self):
        for kind, options in (
            ("range", {"min": 0}),
            ("enum", {"values": [1]}),
            ("type", {"type": "string"}),
            ("length", {"min": 1}),
            ("regex", {"pattern": "a+"}),
        ):
            self.assertIsNone(check(kind, {}, **options))

    def test_types_are_strict_and_number_includes_integer(self):
        valid = {
            "integer": 2,
            "number": 2.5,
            "boolean": True,
            "string": "2",
            "array": [],
            "object": {},
            "null": None,
        }
        for kind, value in valid.items():
            self.assertIsNone(check("type", {"v": value}, type=kind))
        self.assertIsNone(check("type", {"v": 2}, type="number"))
        for value in (True, "2", 2.0, None):
            self.assertEqual(check("type", {"v": value}, type="integer").code, "type")

    def test_nullable_type_is_explicit(self):
        self.assertIsNone(check("type", {"v": None}, type="integer", nullable=True))
        self.assertIsNotNone(check("type", {"v": None}, type="integer"))

    def test_range_boundaries_and_exclusivity(self):
        for value in (0, 1, 2):
            self.assertIsNone(check("range", {"v": value}, min=0, max=2))
        for value in (-1, 3):
            self.assertEqual(check("range", {"v": value}, min=0, max=2).code, "range")
        self.assertIsNotNone(check("range", {"v": 0}, min=0, min_exclusive=True))
        self.assertIsNotNone(check("range", {"v": 2}, max=2, max_exclusive=True))

    def test_range_rejects_boolean_numeric_text_and_nonfinite(self):
        for value in (True, "1", None, float("inf"), float("nan")):
            self.assertEqual(check("range", {"v": value}, min=0).code, "range_type")

    def test_length_uses_unicode_characters_not_bytes(self):
        self.assertIsNone(check("length", {"v": "日本"}, min=2, max=2))
        self.assertIsNone(check("length", {"v": [1, 2]}, max=2))
        self.assertIsNone(check("length", {"v": {"a": 1}}, min=1))
        self.assertEqual(check("length", {"v": 123}, min=1).code, "length_type")

    def test_length_failure_directions(self):
        self.assertEqual(check("length", {"v": []}, min=1).code, "length")
        self.assertEqual(check("length", {"v": "long"}, max=3).code, "length")

    def test_enum_preserves_json_type_identity(self):
        self.assertIsNone(check("enum", {"v": True}, values=[True]))
        self.assertIsNotNone(check("enum", {"v": 1}, values=[True]))
        self.assertIsNotNone(check("enum", {"v": 1.0}, values=[1]))
        self.assertIsNone(
            check("enum", {"v": {"b": 2, "a": 1}}, values=[{"a": 1, "b": 2}])
        )

    def test_pattern_fullmatch_and_wrong_type(self):
        self.assertIsNone(check("regex", {"v": "AB12"}, pattern="[A-Z]{2}\\d+"))
        self.assertIsNotNone(check("regex", {"v": "xxAB12"}, pattern="[A-Z]{2}\\d+"))
        self.assertEqual(check("regex", {"v": 12}, pattern="\\d+").code, "regex_type")

    def test_issues_have_location_and_do_not_expose_record_value(self):
        issue = check("enum", {"v": "private-string"}, values=["a"], severity="warning")
        self.assertEqual(issue.row, 3)
        self.assertEqual(issue.severity, "warning")
        self.assertEqual(issue.field, "v")
        self.assertNotIn("private-string", str(issue.to_dict()))
