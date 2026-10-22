"""Versioned quality specifications reject ambiguity before touching data."""

import unittest

from batchledger.errors import ValidationError
from batchledger.quality import QualitySpec


class QualitySpecTests(unittest.TestCase):
    def test_empty_spec_has_explicit_reproducible_defaults(self):
        spec = QualitySpec.from_dict({})
        self.assertEqual(spec.rules, ())
        self.assertEqual(spec.max_records, 100_000)
        self.assertEqual(spec.to_dict()["version"], 1)
        self.assertEqual(QualitySpec.from_dict(spec.to_dict()), spec)

    def test_order_of_object_keys_does_not_affect_identity(self):
        first = {"rules": [{"id": "r", "kind": "required", "field": "name"}]}
        second = {"rules": [{"field": "name", "kind": "required", "id": "r"}]}
        self.assertEqual(
            QualitySpec.from_dict(first).fingerprint,
            QualitySpec.from_dict(second).fingerprint,
        )

    def test_defaults_and_explicit_defaults_share_identity(self):
        self.assertEqual(
            QualitySpec.from_dict({}).fingerprint,
            QualitySpec.from_dict({"version": 1}).fingerprint,
        )

    def test_rule_options_are_not_mutable_from_caller(self):
        value = {
            "rules": [
                {"id": "e", "kind": "enum", "field": "kind", "values": ["a", "b"]}
            ]
        }
        spec = QualitySpec.from_dict(value)
        value["rules"][0]["values"].append("c")
        options = spec.rules[0].options()
        options["values"].append("d")
        self.assertEqual(spec.rules[0].options()["values"], ["a", "b"])

    def test_unsupported_top_level_keys_fail(self):
        with self.assertRaisesRegex(ValidationError, "unknown"):
            QualitySpec.from_dict({"max_error": 4})

    def test_nonobject_values_fail(self):
        for value in (None, [], "{}", {1: 2}):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                QualitySpec.from_dict(value)

    def test_unknown_versions_fail(self):
        for version in (True, 0, 2, "1", 1.0):
            with self.subTest(version=version), self.assertRaises(ValidationError):
                QualitySpec.from_dict({"version": version})

    def test_rules_require_bounded_array(self):
        for rules in (None, {}, "rules", [None] * 1001):
            with (
                self.subTest(rules_type=type(rules)),
                self.assertRaises(ValidationError),
            ):
                QualitySpec.from_dict({"rules": rules})

    def test_duplicate_and_reserved_ids_rejected(self):
        rule = {"id": "r", "kind": "required", "field": "a"}
        with self.assertRaisesRegex(ValidationError, "unique"):
            QualitySpec.from_dict({"rules": [rule, rule]})
        with self.assertRaisesRegex(ValidationError, "reserved"):
            QualitySpec.from_dict({"rules": [{**rule, "id": "$system"}]})

    def test_invalid_numeric_limits_rejected(self):
        for name in ("max_records", "max_record_bytes", "max_unique_values"):
            for value in (0, -1, True, 1.5, "4"):
                with self.subTest(name=name, value=value):
                    with self.assertRaises(ValidationError):
                        QualitySpec.from_dict({name: value})

    def test_zero_optional_limits_and_null_gates_are_supported(self):
        spec = QualitySpec.from_dict(
            {
                "max_issues": 0,
                "max_field_stats": 0,
                "max_errors": None,
                "max_rows": None,
            }
        )
        self.assertEqual(spec.max_issues, 0)
        self.assertIsNone(spec.max_rows)

    def test_inconsistent_row_bounds_rejected(self):
        for value in (
            {"min_rows": 3, "max_rows": 2},
            {"min_rows": 3, "max_records": 2},
        ):
            with self.assertRaises(ValidationError):
                QualitySpec.from_dict(value)

    def test_allowed_fields_preserve_literal_names(self):
        spec = QualitySpec.from_dict({"allowed_fields": ["a.b", "display name"]})
        self.assertEqual(spec.allowed_fields, ("a.b", "display name"))
        self.assertEqual(
            QualitySpec.from_dict({"allowed_fields": []}).allowed_fields, ()
        )

    def test_allowed_field_duplicates_and_invalid_names_rejected(self):
        for value in (["a", "a"], [""], ["\n"], [3], "a"):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                QualitySpec.from_dict({"allowed_fields": value})


class UnicodeConfigurationTests(unittest.TestCase):
    def test_surrogate_configuration_is_rejected_before_evaluation(self):
        for value in (
            {"allowed_fields": ["\ud800"]},
            {"rules": [{"kind": "required", "id": "\ud800", "field": "id"}]},
            {"rules": [{"kind": "regex", "field": "code", "pattern": "\ud800"}]},
        ):
            with self.subTest(value=repr(value)), self.assertRaises(ValidationError):
                QualitySpec.from_dict(value)
