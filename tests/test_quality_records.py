"""Records crossing the quality boundary must actually be finite JSON."""

import unittest

from batchledger.errors import ValidationError
from batchledger.quality.record import snapshot_record


class RecordBoundaryTests(unittest.TestCase):
    def test_canonical_snapshot_is_detached(self):
        source = {"b": [1], "a": {"v": "日本"}}
        record, payload = snapshot_record(source, 1000)
        self.assertEqual(payload, '{"a":{"v":"日本"},"b":[1]}'.encode())
        record["b"].append(2)
        self.assertEqual(source["b"], [1])

    def test_nonobject_and_nonjson_nested_values_fail(self):
        for value in ([], None, {"v": ()}, {"v": object()}, {"v": {1: "x"}}):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                snapshot_record(value, 1000)

    def test_nonfinite_numbers_fail(self):
        for value in (float("nan"), float("inf"), -float("inf")):
            with self.assertRaises(ValidationError):
                snapshot_record({"value": [value]}, 1000)

    def test_cycles_fail_but_shared_noncyclic_references_are_copied(self):
        cyclic = {}
        cyclic["self"] = cyclic
        with self.assertRaisesRegex(ValidationError, "cyclic"):
            snapshot_record(cyclic, 1000)
        shared = [1]
        record, _ = snapshot_record({"a": shared, "b": shared}, 1000)
        record["a"].append(2)
        self.assertEqual(record["b"], [1])

    def test_nesting_limit(self):
        value = {}
        for _ in range(65):
            value = {"v": value}
        with self.assertRaisesRegex(ValidationError, "nesting"):
            snapshot_record(value, 10000)

    def test_byte_limit_accounts_for_unicode_bytes(self):
        value = {"v": "日本"}
        _, payload = snapshot_record(value, 1000)
        self.assertEqual(snapshot_record(value, len(payload))[0], value)
        with self.assertRaisesRegex(ValidationError, "byte"):
            snapshot_record(value, len(payload) - 1)

    def test_node_limit_stops_giant_containers_before_serialization(self):
        with self.assertRaisesRegex(ValidationError, "size"):
            snapshot_record({"v": [None] * 100}, 20)

    def test_invalid_unicode_surrogate_has_domain_error(self):
        with self.assertRaisesRegex(ValidationError, "Unicode"):
            snapshot_record({"v": "\ud800"}, 1000)
