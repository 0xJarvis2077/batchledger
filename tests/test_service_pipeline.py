from pathlib import Path
import tempfile
import unittest

from batchledger.errors import ValidationError
from batchledger.pipeline import JobQueue, Runner, RetryPolicy
from batchledger.services.pipeline import builtin_handlers, prepare_plan
from batchledger.storage.catalog import Catalog
from batchledger.storage.workspace import Workspace


class BuiltinPipelineTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        Workspace.initialize(self.root / "work")
        self.catalog = Catalog(self.root / "work")
        self.addCleanup(self.catalog.close)
        (self.root / "input.csv").write_text("id,qty\na,2\nb,3\n", encoding="utf-8")
        self.definition = {
            "version": 1,
            "steps": [
                {
                    "id": "read",
                    "kind": "ingest",
                    "depends_on": [],
                    "config": {"name": "raw", "path": "input.csv"},
                },
                {
                    "id": "cast",
                    "kind": "transform",
                    "depends_on": ["read"],
                    "config": {
                        "name": "typed",
                        "plan": {
                            "operations": [
                                {"op": "cast", "field": "qty", "to": "integer"}
                            ]
                        },
                    },
                },
                {
                    "id": "gate",
                    "kind": "quality",
                    "depends_on": ["cast"],
                    "config": {
                        "name": "checked",
                        "spec": {
                            "rules": [
                                {"id": "ids", "kind": "unique", "fields": ["id"]}
                            ],
                            "max_errors": 0,
                        },
                    },
                },
            ],
        }

    def test_full_pipeline_has_immutable_checkpoint_results(self):
        plan = prepare_plan(self.catalog, self.definition, self.root)
        queue = JobQueue(self.catalog.database)
        job = queue.enqueue(plan, "synthetic-run")
        completed = Runner(queue, builtin_handlers(self.catalog)).run_once(
            "test-worker"
        )
        self.assertEqual(completed.state, "succeeded")
        output = completed.result["steps"]["gate"]["dataset_id"]
        self.assertEqual(
            list(self.catalog.records(output)),
            [{"id": "a", "qty": 2}, {"id": "b", "qty": 3}],
        )
        self.assertEqual(len(queue.checkpoints(job.id)), 3)
        self.assertEqual(queue.enqueue(plan, "synthetic-run").id, job.id)

    def test_changed_source_fails_without_publishing_input(self):
        plan = prepare_plan(self.catalog, self.definition, self.root)
        queue = JobQueue(self.catalog.database)
        queue.enqueue(plan, "changed-source")
        (self.root / "input.csv").write_text("id,qty\nc,9\n", encoding="utf-8")
        job = Runner(queue, builtin_handlers(self.catalog)).run_once("test-worker")
        self.assertEqual(job.state, "dead")
        self.assertIn("source changed", job.last_error)
        self.assertEqual(self.catalog.summary()["datasets"], 0)

    def test_failed_quality_gate_stops_pipeline(self):
        (self.root / "input.csv").write_text("id,qty\na,2\na,3\n", encoding="utf-8")
        plan = prepare_plan(self.catalog, self.definition, self.root)
        queue = JobQueue(self.catalog.database)
        job = queue.enqueue(plan, "quality-failure")
        result = Runner(queue, builtin_handlers(self.catalog)).run_once("worker")
        self.assertEqual(result.state, "dead")
        self.assertIn("quality gate failed", result.last_error)
        self.assertIsNone(result.result)
        self.assertEqual(set(queue.checkpoints(job.id)), {"read", "cast"})
        self.assertEqual(len(self.catalog.datasets.list(label="checked.report")), 1)

    def test_restart_skips_already_published_input(self):
        plan = prepare_plan(self.catalog, self.definition, self.root)
        now = [100.0]
        queue = JobQueue(self.catalog.database, clock=lambda: now[0])
        job = queue.enqueue(plan, "restart", retry_policy=RetryPolicy(base_delay=0))
        handlers = builtin_handlers(self.catalog)
        original = handlers["transform"]
        handlers["transform"] = lambda config, inputs: (_ for _ in ()).throw(
            OSError("transient")
        )
        first = Runner(queue, handlers, clock=lambda: now[0]).run_once("first")
        self.assertEqual(first.state, "pending")
        (self.root / "input.csv").unlink()
        handlers["transform"] = original
        completed = Runner(queue, handlers, clock=lambda: now[0]).run_once("second")
        self.assertEqual(completed.state, "succeeded")
        self.assertEqual(len(queue.checkpoints(job.id)), 3)

    def test_invalid_processor_rejected_before_enqueue(self):
        for kind, config in (
            ("shell", {"name": "bad", "plan": {}}),
            ("ingest", {"name": "bad", "path": "input.csv", "options": {"unknown": 1}}),
            ("quality", {"name": "bad", "spec": {}}),
        ):
            with self.subTest(kind=kind), self.assertRaises(ValidationError):
                prepare_plan(
                    self.catalog,
                    {
                        "version": 1,
                        "steps": [{"id": "step", "kind": kind, "config": config}],
                    },
                    self.root,
                )
