"""Immutable dataset outputs are separate from fenced mutable execution pointers."""

from pathlib import Path
import tempfile
import unittest

from batchledger.pipeline import JobQueue, RetryPolicy, Runner
from batchledger.storage import Catalog, Workspace


class CatalogPipelineTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name) / "workspace"
        Workspace.initialize(self.root)
        self.catalog = Catalog(self.root)
        self.addCleanup(self.catalog.close)
        self.now = 0
        self.queue = JobQueue(self.catalog.database, clock=lambda: self.now)

    def test_handler_dataset_roundtrip_with_lineage(self):
        plan = {
            "version": 1,
            "steps": [
                {"id": "source", "kind": "source", "config": {"value": 3}},
                {"id": "double", "kind": "double", "depends_on": ["source"]},
            ],
        }
        self.queue.enqueue(plan, "one")

        def source(config, inputs):
            dataset = self.catalog.put("source", [{"value": config["value"]}])
            return {"dataset_id": dataset.id}

        def double(config, inputs):
            parent_id = inputs["source"]["dataset_id"]
            rows = (
                {"value": row["value"] * 2} for row in self.catalog.records(parent_id)
            )
            dataset = self.catalog.put("double", rows, parent_id=parent_id)
            return {"dataset_id": dataset.id}

        completed = Runner(self.queue, {"source": source, "double": double}).run_once(
            "worker"
        )
        result_id = completed.result["steps"]["double"]["dataset_id"]
        self.assertEqual(list(self.catalog.records(result_id)), [{"value": 6}])
        self.assertEqual(len(self.catalog.lineage(result_id)), 2)
        self.assertEqual(completed.state, "succeeded")

    def test_expired_handler_output_is_unreferenced_until_valid_retry(self):
        plan = {"version": 1, "steps": [{"id": "source", "kind": "source"}]}
        job = self.queue.enqueue(
            plan, "one", retry_policy=RetryPolicy(base_delay=0, max_delay=0)
        )
        produced = []

        def late(config, inputs):
            dataset = self.catalog.put("source", [{"value": 7}])
            produced.append(dataset.id)
            self.now = 5
            return {"dataset_id": dataset.id}

        expired = Runner(self.queue, {"source": late}).run_once("old", lease_seconds=5)
        self.assertEqual(expired.state, "running")
        self.assertIsNone(expired.result)
        self.assertEqual(self.queue.checkpoints(job.id), {})
        self.assertEqual(list(self.catalog.records(produced[0])), [{"value": 7}])

        def retry(config, inputs):
            dataset = self.catalog.put("source", [{"value": 7}])
            return {"dataset_id": dataset.id}

        completed = Runner(self.queue, {"source": retry}).run_once("replacement")
        self.assertEqual(completed.state, "succeeded")
        self.assertEqual(completed.result["steps"]["source"]["dataset_id"], produced[0])

    def test_cancelled_job_does_not_remove_existing_immutable_dataset(self):
        dataset = self.catalog.put("existing", [{"value": 1}])
        job = self.queue.enqueue(
            {"version": 1, "steps": [{"id": "a", "kind": "x"}]}, "one"
        )
        self.queue.cancel(job.id)
        self.assertEqual(list(self.catalog.records(dataset.id)), [{"value": 1}])
        self.assertEqual(self.queue.get(job.id).state, "cancelled")

    def test_catalog_backup_preserves_queue_tables(self):
        from batchledger.storage.backup import backup_catalog

        job = self.queue.enqueue(
            {"version": 1, "steps": [{"id": "a", "kind": "x"}]}, "one"
        )
        destination = Path(self.folder.name) / "backup.sqlite3"
        backup_catalog(self.catalog.database, destination)
        from batchledger.storage.database import Database

        with Database(destination) as database:
            self.assertEqual(JobQueue(database).get(job.id), job)
