"""Business-key differences retain exact counts while bounding diagnostic output."""

from pathlib import Path
import tempfile
import unittest

from batchledger.delivery import DiffLimits, diff_datasets
from batchledger.delivery.diff import changed_fields
from batchledger.errors import ValidationError
from batchledger.storage import Catalog, Workspace


class DatasetDiffTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        Workspace.initialize(self.root / "workspace")
        self.catalog = Catalog(self.root / "workspace")
        self.addCleanup(self.catalog.close)

    def compare(self, before, after, keys=None, **kwargs):
        left = self.catalog.put("before", before)
        right = self.catalog.put("after", after)
        return diff_datasets(self.catalog, left.id, right.id, keys or ["id"], **kwargs)

    def test_all_categories_have_exact_counts_and_changed_fields(self):
        result = self.compare(
            [{"id": 1, "v": "old"}, {"id": 2}, {"id": 3, "v": 2}],
            [{"id": 1, "v": "new"}, {"id": 3, "v": 2}, {"id": 4}],
        )
        self.assertEqual(
            result["counts"], {"added": 1, "removed": 1, "changed": 1, "unchanged": 1}
        )
        self.assertEqual(result["samples"]["changed"][0]["changed_fields"], ["v"])
        self.assertEqual(result["samples"]["added"][0]["before"], None)
        self.assertEqual(result["samples"]["removed"][0]["after"], None)

    def test_composite_keys_and_literal_dots(self):
        result = self.compare(
            [{"id": 1, "region.code": "x", "v": 1}],
            [
                {"id": 1, "region.code": "x", "v": 2},
                {"id": 1, "region.code": "y", "v": 3},
            ],
            keys=["id", "region.code"],
        )
        self.assertEqual(result["counts"]["changed"], 1)
        self.assertEqual(result["samples"]["added"][0]["key"], [1, "y"])

    def test_boolean_integer_float_and_null_keys_are_distinct(self):
        rows = [{"id": True}, {"id": 1}, {"id": 1.0}, {"id": None}]
        result = self.compare(rows, list(reversed(rows)))
        self.assertEqual(result["counts"]["unchanged"], 4)
        self.assertEqual(result["counts"]["changed"], 0)

    def test_nested_keys_use_canonical_object_order(self):
        result = self.compare([{"id": {"b": 2, "a": 1}}], [{"id": {"a": 1, "b": 2}}])
        self.assertEqual(result["counts"]["unchanged"], 1)

    def test_missing_and_duplicate_keys_fail_both_sides(self):
        for before, after in (
            ([{}], []),
            ([], [{}]),
            ([{"id": 1}, {"id": 1}], []),
            ([], [{"id": 1}, {"id": 1}]),
        ):
            with (
                self.subTest(before=before, after=after),
                self.assertRaises(ValidationError),
            ):
                self.compare(before, after)

    def test_sample_count_and_byte_limits_do_not_change_totals(self):
        result = self.compare([], [{"id": i} for i in range(10)], sample_limit=2)
        self.assertEqual(result["counts"]["added"], 10)
        self.assertEqual(len(result["samples"]["added"]), 2)
        self.assertEqual(result["omitted_samples"]["added"], 8)
        result = self.compare(
            [], [{"id": 1, "long": "x" * 100}], limits=DiffLimits(max_sample_bytes=10)
        )
        self.assertEqual(result["counts"]["added"], 1)
        self.assertEqual(result["samples"]["added"], [])

    def test_samples_are_sorted_independently_of_input_order(self):
        result = self.compare([], [{"id": "z"}, {"id": "a"}, {"id": "m"}])
        self.assertEqual(
            [x["key"] for x in result["samples"]["added"]], [["a"], ["m"], ["z"]]
        )

    def test_zero_sample_limit_supports_counts_only(self):
        result = self.compare([], [{"id": 1}], sample_limit=0)
        self.assertEqual(result["counts"]["added"], 1)
        self.assertEqual(result["samples"]["added"], [])

    def test_hard_row_key_record_and_index_limits_fail(self):
        for limits in (
            DiffLimits(max_rows=1),
            DiffLimits(max_key_bytes=2),
            DiffLimits(max_record_bytes=5),
            DiffLimits(max_index_bytes=5),
        ):
            with self.subTest(limits=limits), self.assertRaises(ValidationError):
                self.compare([{"id": "a"}, {"id": "b"}], [], limits=limits)

    def test_temp_index_removed_after_success_and_invalid_source(self):
        directory = self.root / "scratch"
        directory.mkdir()
        self.compare([{"id": 1}], [], temporary_directory=directory)
        self.assertEqual(list(directory.iterdir()), [])
        with self.assertRaises(ValidationError):
            self.compare([{}], [], temporary_directory=directory)
        self.assertEqual(list(directory.iterdir()), [])

    def test_invalid_keys_and_sample_limits_rejected(self):
        dataset = self.catalog.put("empty", [])
        for keys in ([], "id", [""], [1], ["id", "id"]):
            with self.assertRaises(ValidationError):
                diff_datasets(self.catalog, dataset.id, dataset.id, keys)
        for value in (-1, 1001, True):
            with self.assertRaises(ValidationError):
                diff_datasets(self.catalog, dataset.id, dataset.id, ["id"], value)

    def test_empty_versions_and_identical_version(self):
        self.assertEqual(sum(self.compare([], [])["counts"].values()), 0)
        dataset = self.catalog.put("same", [{"id": 1}])
        result = diff_datasets(self.catalog, dataset.id, dataset.id, ["id"])
        self.assertEqual(result["counts"]["unchanged"], 1)

    def test_field_changes_distinguish_missing_null_and_type(self):
        self.assertEqual(
            changed_fields({"a": None, "b": 1}, {"b": True, "c": None}), ["a", "b", "c"]
        )
        self.assertEqual(
            changed_fields({"a": {"x": 1, "y": 2}}, {"a": {"y": 2, "x": 1}}), []
        )
