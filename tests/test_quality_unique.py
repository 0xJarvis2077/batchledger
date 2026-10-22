"""Run-local indexes avoid hash collisions and preserve first-row evidence."""

from pathlib import Path
import tempfile
import unittest

from batchledger.errors import ValidationError
from batchledger.quality.rule_spec import parse_rule
from batchledger.quality.uniqueness import UniqueCheck, UniqueIndex


def unique(**options):
    return UniqueCheck(parse_rule({"id": "u", "kind": "unique", "fields": ["a"],
                                  **options}, 0))


class UniqueIndexTests(unittest.TestCase):
    def test_duplicate_returns_first_occurrence(self):
        with UniqueIndex(10) as index:
            self.assertIsNone(index.observe("u", "key", 2))
            self.assertEqual(index.observe("u", "key", 5), 2)
            self.assertEqual(index.observe("u", "key", 7), 2)
            self.assertEqual(index.count, 1)

    def test_rule_namespaces_are_independent(self):
        with UniqueIndex(10) as index:
            self.assertIsNone(index.observe("u", "key", 1))
            self.assertIsNone(index.observe("v", "key", 2))
            self.assertEqual(index.count, 2)

    def test_limit_only_counts_distinct_rule_keys(self):
        with UniqueIndex(1) as index:
            index.observe("u", "key", 1)
            self.assertEqual(index.observe("u", "key", 2), 1)
            with self.assertRaisesRegex(ValidationError, "limit"):
                index.observe("u", "other", 3)
            self.assertEqual(index.count, 1)

    def test_context_cleanup_on_success_and_exception(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with UniqueIndex(3, root) as index:
                index.observe("u", "key", 1)
                self.assertEqual(len(list(root.iterdir())), 1)
            self.assertEqual(list(root.iterdir()), [])
            with self.assertRaisesRegex(RuntimeError, "stop"):
                with UniqueIndex(3, root):
                    raise RuntimeError("stop")
            self.assertEqual(list(root.iterdir()), [])

    def test_close_is_idempotent_and_closed_index_cannot_be_used(self):
        index = UniqueIndex(3)
        index.close()
        with self.assertRaises(RuntimeError):
            index.observe("u", "key", 1)
        with index:
            index.observe("u", "key", 1)
        index.close()
        with self.assertRaises(RuntimeError):
            index.observe("u", "key", 2)

    def test_context_reentry_is_rejected_without_losing_original_index(self):
        with UniqueIndex(3) as index:
            index.observe("u", "k", 1)
            with self.assertRaises(RuntimeError):
                index.__enter__()
            self.assertEqual(index.observe("u", "k", 2), 1)

    def test_reuse_after_close_starts_empty(self):
        index = UniqueIndex(3)
        with index:
            index.observe("u", "k", 1)
        with index:
            self.assertEqual(index.count, 0)
            self.assertIsNone(index.observe("u", "k", 1))

    def test_invalid_maximum_rejected(self):
        for value in (0, -1, True, "2"):
            with self.assertRaises(ValidationError):
                UniqueIndex(value)


class UniqueRuleTests(unittest.TestCase):
    def test_composite_key_uses_all_fields(self):
        check = unique(fields=["a", "b"])
        with UniqueIndex(10) as index:
            self.assertIsNone(check.check({"a": 1, "b": 2}, 1, index))
            self.assertIsNone(check.check({"a": 1, "b": 3}, 2, index))
            issue = check.check({"a": 1, "b": 2}, 3, index)
            self.assertEqual(issue.related_row, 1)
            self.assertEqual(issue.row, 3)

    def test_boolean_integer_and_float_have_distinct_keys(self):
        check = unique()
        with UniqueIndex(10) as index:
            for row, value in enumerate((True, 1, 1.0), 1):
                self.assertIsNone(check.check({"a": value}, row, index))

    def test_missing_and_null_skipped_by_default(self):
        with UniqueIndex(10) as index:
            for row, record in enumerate(({}, {"a": None}, {}, {"a": None}), 1):
                self.assertIsNone(unique().check(record, row, index))
            self.assertEqual(index.count, 0)

    def test_missing_and_null_are_distinct_when_included(self):
        check = unique(ignore_null=False)
        with UniqueIndex(10) as index:
            self.assertIsNone(check.check({}, 1, index))
            self.assertIsNone(check.check({"a": None}, 2, index))
            self.assertEqual(check.check({}, 3, index).related_row, 1)
            self.assertEqual(check.check({"a": None}, 4, index).related_row, 2)

    def test_nested_objects_have_canonical_key_order(self):
        check = unique(severity="warning")
        with UniqueIndex(10) as index:
            check.check({"a": {"x": 1, "y": 2}}, 1, index)
            issue = check.check({"a": {"y": 2, "x": 1}}, 2, index)
            self.assertEqual(issue.severity, "warning")
            self.assertEqual(issue.code, "unique")

    def test_key_delimiters_do_not_cause_composite_collisions(self):
        check = unique(fields=["a", "b"])
        with UniqueIndex(10) as index:
            self.assertIsNone(check.check({"a": "a|b", "b": "c"}, 1, index))
            self.assertIsNone(check.check({"a": "a", "b": "b|c"}, 2, index))
