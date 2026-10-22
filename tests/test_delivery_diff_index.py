"""The temporary index owns its resources and rejects unsupported boundaries."""

from pathlib import Path
import tempfile
import unittest

from batchledger.delivery.diff_index import DiffIndex, DiffLimits
from batchledger.errors import ValidationError


class DiffIndexTests(unittest.TestCase):
    def test_limits_validate_all_fields(self):
        for key in DiffLimits.__dataclass_fields__:
            with self.assertRaises(ValidationError):
                DiffLimits(**{key: 0})

    def test_index_requires_context_and_safe_table_name(self):
        index = DiffIndex(DiffLimits())
        with self.assertRaises(RuntimeError):
            index.add("left_rows", {"id": 1}, ["id"])
        with index:
            with self.assertRaises(ValidationError):
                index.add("left_rows; DROP TABLE left_rows", {"id": 1}, ["id"])

    def test_nested_context_rejected_without_leaking(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with DiffIndex(DiffLimits(), root) as index:
                with self.assertRaises(RuntimeError):
                    index.__enter__()
                index.add("left_rows", {"id": 1}, ["id"])
            self.assertEqual(list(root.iterdir()), [])

    def test_duplicate_insert_does_not_increment_counters(self):
        with DiffIndex(DiffLimits()) as index:
            index.add("left_rows", {"id": 1}, ["id"])
            size = index.bytes
            with self.assertRaises(ValidationError):
                index.add("left_rows", {"id": 1}, ["id"])
            self.assertEqual(index.rows["left_rows"], 1)
            self.assertEqual(index.bytes, size)

    def test_close_is_idempotent(self):
        index = DiffIndex(DiffLimits())
        index.close()
        with index:
            index.add("right_rows", {"id": 1}, ["id"])
        index.close()
