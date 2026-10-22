"""Limits and snapshots protect public boundaries independently of worker success."""

from pathlib import Path
import tempfile
import unittest

from batchledger.errors import ValidationError
from batchledger.pipeline import JobQueue, PipelinePlan
from batchledger.pipeline.validation import timestamp
from batchledger.storage.database import Database


class BoundaryTests(unittest.TestCase):
    def test_dense_acyclic_plan_exceeds_edge_budget(self):
        steps = [
            {
                "id": f"s{index}",
                "kind": "work",
                "depends_on": [f"s{previous}" for previous in range(index)],
            }
            for index in range(100)
        ]
        with self.assertRaisesRegex(ValidationError, "edge limit"):
            PipelinePlan.from_dict({"version": 1, "steps": steps})

    def test_nonobject_step_and_tuple_config_are_rejected(self):
        for steps in (
            ["work"],
            [{"id": "a", "kind": "x", "config": {"values": (1, 2)}}],
        ):
            with self.subTest(steps=steps), self.assertRaises(ValidationError):
                PipelinePlan.from_dict({"version": 1, "steps": steps})

    def test_timestamp_integer_overflow_is_domain_error(self):
        with self.assertRaises(ValidationError):
            timestamp(10**1000)

    def test_result_exports_are_detached_from_persisted_state(self):
        with tempfile.TemporaryDirectory() as folder:
            with Database(Path(folder) / "catalog.db") as database:
                queue = JobQueue(database)
                job = queue.enqueue(
                    {"version": 1, "steps": [{"id": "a", "kind": "x"}]}, "one", now=0
                )
                lease = queue.claim("worker", now=0)
                queue.checkpoint(lease, "a", {"nested": [1]}, now=1)
                completed = queue.complete(lease, {"nested": [1]}, now=2)
                exported = completed.to_dict()
                exported["result"]["nested"].append(2)
                exported["plan"]["steps"].clear()
                self.assertEqual(queue.get(job.id).result, {"nested": [1]})
                self.assertEqual(len(queue.get(job.id).plan.steps), 1)

    def test_invalid_lease_and_unicode_request_fail_before_sql_mutation(self):
        with tempfile.TemporaryDirectory() as folder:
            with Database(Path(folder) / "catalog.db") as database:
                queue = JobQueue(database)
                plan = {"version": 1, "steps": [{"id": "a", "kind": "x"}]}
                with self.assertRaises(ValidationError):
                    queue.enqueue(plan, "\ud800", now=0)
                self.assertEqual(queue.list(), ())
                with self.assertRaises(ValidationError):
                    queue.heartbeat(None, now=0)
