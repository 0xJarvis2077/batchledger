from pathlib import Path
import tempfile
import unittest

from batchledger.errors import NotFoundError, ValidationError
from batchledger.storage.config import WorkspaceConfig
from batchledger.storage.database import Database
from batchledger.storage.datasets import DatasetRepository


class DatasetTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.database = Database(Path(self.folder.name) / "db")
        self.addCleanup(self.folder.cleanup)
        self.addCleanup(self.database.close)
        self.repository = DatasetRepository(self.database)

    def test_roundtrip_and_pagination(self):
        records = [{"id": value, "text": "测试"} for value in range(7)]
        item = self.repository.put("input", iter(records), {"source": "synthetic"})
        self.assertEqual(item.row_count, 7)
        self.assertEqual(list(self.repository.iter_records(item.id)), records)
        self.assertEqual(
            list(self.repository.iter_records(item.id, after=1, limit=2)), records[2:4]
        )
        self.assertEqual(self.repository.verify(item.id)["rows"], 7)

    def test_idempotent_and_order_sensitive(self):
        first = self.repository.put("input", [{"b": 2, "a": 1}, {"a": 3}])
        same = self.repository.put("input", [{"a": 1, "b": 2}, {"a": 3}])
        reversed_item = self.repository.put("input", [{"a": 3}, {"a": 1, "b": 2}])
        self.assertEqual(first, same)
        self.assertNotEqual(first.id, reversed_item.id)
        self.assertEqual(len(self.repository.list()), 2)
        self.assertEqual(
            self.database.connection.execute("SELECT COUNT(*) FROM audit").fetchone()[
                0
            ],
            2,
        )

    def test_lineage_and_metadata_are_identity(self):
        parent = self.repository.put("source", [{"a": 1}])
        child = self.repository.put("source", [{"a": 1}], parent_id=parent.id)
        other = self.repository.put("source", [{"a": 1}], metadata={"rule": 1})
        self.assertEqual(len({parent.id, child.id, other.id}), 3)
        self.assertEqual(child.parent_id, parent.id)

    def test_input_and_return_values_cannot_mutate_storage(self):
        rows = [{"nested": [1]}]
        metadata = {"nested": [2]}
        item = self.repository.put("data", rows, metadata)
        rows[0]["nested"].append(3)
        item.metadata["nested"].append(4)
        self.assertEqual(list(self.repository.iter_records(item.id)), [{"nested": [1]}])
        self.assertEqual(self.repository.get(item.id).metadata, {"nested": [2]})

    def test_empty_dataset(self):
        item = self.repository.put("empty", [])
        self.assertEqual(item.row_count, 0)
        self.assertEqual(list(self.repository.iter_records(item.id)), [])
        self.assertTrue(self.repository.verify(item.id)["verified"])

    def test_missing_dataset_and_parent(self):
        with self.assertRaises(NotFoundError):
            self.repository.get("f" * 64)
        with self.assertRaises(NotFoundError):
            self.repository.put("child", [], parent_id="f" * 64)
        self.assertEqual(self.repository.list(), [])

    def test_bad_rows_rollback(self):
        for bad in ([], "text", {1: "key"}, {"x": float("nan")}):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                self.repository.put("bad", [{"valid": True}, bad])
        self.assertEqual(self.repository.list(), [])
        self.assertEqual(
            self.database.connection.execute("SELECT COUNT(*) FROM records").fetchone()[
                0
            ],
            0,
        )

    def test_generator_failure_is_atomic(self):
        def broken():
            yield {"id": 1}
            raise RuntimeError("source failed")

        with self.assertRaises(RuntimeError):
            self.repository.put("data", broken())
        self.assertEqual(self.repository.list(), [])
        self.assertEqual(
            self.database.connection.execute("SELECT COUNT(*) FROM audit").fetchone()[
                0
            ],
            0,
        )

    def test_derived_stream_does_not_require_materialization(self):
        item = self.repository.put("source", ({"n": n} for n in range(20)))
        result = self.repository.put(
            "derived", self.repository.iter_records(item.id), parent_id=item.id
        )
        self.assertEqual(result.row_count, 20)

    def test_limit_validation(self):
        for kwargs in ({"limit": 0}, {"after": "not-id"}, {"limit": True}):
            with self.assertRaises(ValidationError):
                self.repository.list(**kwargs)

    def test_name_filter_and_cursor(self):
        items = [self.repository.put("batch", [{"n": n}]) for n in range(3)]
        self.repository.put("other", [])
        ordered = sorted(items, key=lambda item: item.id)
        self.assertEqual(self.repository.list(label="batch", limit=1), ordered[:1])
        self.assertEqual(
            self.repository.list(label="batch", after=ordered[0].id), ordered[1:]
        )


class DatasetLimitTests(unittest.TestCase):
    def test_dataset_limits_are_atomic(self):
        with tempfile.TemporaryDirectory() as folder:
            config = WorkspaceConfig(
                max_dataset_rows=2, max_record_bytes=16, max_metadata_bytes=16
            )
            with Database(Path(folder) / "db", config) as database:
                repository = DatasetRepository(database)
                for records, meta in (
                    ([{}, {}, {}], {}),
                    ([{"long": "x" * 20}], {}),
                    ([], {"long": "x" * 20}),
                ):
                    with self.assertRaises(ValidationError):
                        repository.put("data", records, meta)
                    self.assertEqual(repository.list(), [])
