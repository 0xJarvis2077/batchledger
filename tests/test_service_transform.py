from pathlib import Path
import tempfile
import unittest

from batchledger.errors import IntegrityError, ValidationError
from batchledger.services.transform import replay_transform, run_transform
from batchledger.storage.catalog import Catalog
from batchledger.storage.workspace import Workspace
from batchledger.transform import TransformPlan


class PersistentTransformTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        Workspace.initialize(self.root)
        self.catalog = Catalog(self.root)
        self.addCleanup(self.catalog.close)
        self.source = self.catalog.put(
            "raw", [{"id": "a", "qty": "2"}, {"id": "b", "qty": "3"}]
        )
        self.plan = TransformPlan.from_dict(
            {
                "operations": [
                    {"op": "cast", "field": "qty", "to": "integer"},
                    {
                        "op": "derive",
                        "field": "double",
                        "expression": {"multiply": [{"field": "qty"}, {"literal": 2}]},
                    },
                ]
            }
        )

    def test_output_has_full_replayable_evidence(self):
        result = run_transform(self.catalog, self.source.id, "clean", self.plan)
        self.assertEqual(
            list(self.catalog.records(result["dataset_id"])),
            [{"id": "a", "qty": 2, "double": 4}, {"id": "b", "qty": 3, "double": 6}],
        )
        self.assertEqual(
            replay_transform(self.catalog, result["dataset_id"])["replayed"], True
        )
        self.assertEqual(
            run_transform(self.catalog, self.source.id, "clean", self.plan), result
        )
        self.assertEqual(self.catalog.summary()["datasets"], 4)
        self.assertEqual(list(self.catalog.records(self.source.id))[0]["qty"], "2")

    def test_late_cast_error_publishes_no_output(self):
        source = self.catalog.put("bad", [{"qty": "2"}, {"qty": "invalid"}])
        with self.assertRaises(ValidationError):
            run_transform(self.catalog, source.id, "clean", self.plan)
        self.assertEqual(self.catalog.summary()["datasets"], 2)

    def test_tampered_input_rejected_before_publication(self):
        self.catalog.database.connection.execute(
            "UPDATE records SET payload='{}' WHERE dataset_id=?", (self.source.id,)
        )
        with self.assertRaises(IntegrityError):
            run_transform(
                self.catalog,
                self.source.id,
                "clean",
                TransformPlan.from_dict({"operations": []}),
            )
        self.assertEqual(self.catalog.summary()["datasets"], 1)

    def test_replay_rejects_ordinary_dataset(self):
        with self.assertRaises(ValidationError):
            replay_transform(self.catalog, self.source.id)

    def test_replay_detects_changed_output(self):
        result = run_transform(self.catalog, self.source.id, "clean", self.plan)
        self.catalog.database.connection.execute(
            "UPDATE records SET payload='{}' WHERE dataset_id=? AND ordinal=0",
            (result["dataset_id"],),
        )
        with self.assertRaises(IntegrityError):
            replay_transform(self.catalog, result["dataset_id"])
