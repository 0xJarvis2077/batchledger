import unittest

from batchledger.errors import ValidationError
from batchledger.storage.identifiers import content_id, integer, name, object_value


class IdentifierTests(unittest.TestCase):
    def test_safe_names(self):
        for value in ("batch", "Run-2.0", "A_b"):
            self.assertEqual(name(value), value)

    def test_reject_unsafe_names(self):
        for value in ("", "../a", "/root", "0start", "a/b", "a\n", "a" * 129, None):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                name(value)

    def test_hash(self):
        self.assertEqual(content_id("a" * 64), "a" * 64)
        for value in ("a", "G" * 64, "A" * 64, 2):
            with self.assertRaises(ValidationError):
                content_id(value)

    def test_integer_strict(self):
        self.assertEqual(integer(5, "size", 1, 10), 5)
        for value in (True, False, 1.0, "1", -1, 2**64):
            with self.assertRaises(ValidationError):
                integer(value, "size")

    def test_nested_object_keys(self):
        self.assertEqual(object_value({"a": [{"b": 1}]}), {"a": [{"b": 1}]})
        for value in ([], {"a": {1: "x"}}, {"a": [{False: 0}]}):
            with self.assertRaises(ValidationError):
                object_value(value)
