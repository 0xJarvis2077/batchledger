"""Real runner flows cover dependency routing, partial failure and cancellation."""

from pathlib import Path
import tempfile
import unittest

from batchledger.errors import ValidationError
from batchledger.pipeline import JobQueue, RetryPolicy, Runner
from batchledger.storage.database import Database


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "catalog.db"
        self.database = Database(self.path)
        self.addCleanup(self.database.close)
        self.now = 0.0
        self.queue = JobQueue(self.database, clock=lambda: self.now)

    def enqueue(self, steps, policy=None):
        return self.queue.enqueue(
            {"version": 1, "steps": steps},
            "one",
            retry_policy=policy or RetryPolicy(base_delay=0, max_delay=0),
        )

    def test_empty_queue_does_not_call_handlers(self):
        def handler(config, inputs):
            self.fail("handler called without a job")

        self.assertIsNone(Runner(self.queue, {"work": handler}).run_once("w"))

    def test_dag_inputs_include_only_direct_dependencies(self):
        job = self.enqueue(
            [
                {"id": "read", "kind": "source", "config": {"value": 2}},
                {
                    "id": "left",
                    "kind": "add",
                    "depends_on": ["read"],
                    "config": {"by": 3},
                },
                {
                    "id": "right",
                    "kind": "add",
                    "depends_on": ["read"],
                    "config": {"by": 5},
                },
                {"id": "join", "kind": "join", "depends_on": ["left", "right"]},
            ]
        )
        observed = []

        def add(config, inputs):
            observed.append(set(inputs))
            return {"value": inputs["read"]["value"] + config["by"]}

        def join(config, inputs):
            observed.append(set(inputs))
            return {"value": sum(item["value"] for item in inputs.values())}

        runner = Runner(
            self.queue,
            {"source": lambda config, inputs: config, "add": add, "join": join},
        )
        result = runner.run_once("w")
        self.assertEqual(result.id, job.id)
        self.assertEqual(result.state, "succeeded")
        self.assertEqual(result.result["steps"]["join"], {"value": 12})
        self.assertEqual(observed, [{"read"}, {"read"}, {"left", "right"}])

    def test_retry_skips_successful_checkpoint_after_process_reopen(self):
        job = self.enqueue(
            [
                {"id": "first", "kind": "first"},
                {"id": "second", "kind": "second", "depends_on": ["first"]},
            ]
        )
        calls = []

        def first(config, inputs):
            calls.append("first")
            return {"value": 7}

        def failing(config, inputs):
            calls.append("failure")
            raise OSError("temporary source unavailable")

        result = Runner(self.queue, {"first": first, "second": failing}).run_once("w")
        self.assertEqual(result.state, "pending")
        self.assertEqual(self.queue.checkpoints(job.id), {"first": {"value": 7}})
        self.database.close()
        with Database(self.path) as database:
            queue = JobQueue(database, clock=lambda: 1)

            def recovered(config, inputs):
                calls.append("recovered")
                return {"value": inputs["first"]["value"] + 1}

            result = Runner(queue, {"first": first, "second": recovered}).run_once(
                "new"
            )
        self.assertEqual(result.state, "succeeded")
        self.assertEqual(calls, ["first", "failure", "recovered"])

    def test_unknown_handler_rejects_whole_plan_before_any_side_effect(self):
        calls = []
        job = self.enqueue(
            [
                {"id": "a", "kind": "known"},
                {"id": "b", "kind": "unknown", "depends_on": ["a"]},
            ]
        )
        result = Runner(
            self.queue, {"known": lambda config, inputs: calls.append(1) or {}}
        ).run_once("w")
        self.assertEqual(result.state, "dead")
        self.assertEqual(calls, [])
        self.assertEqual(self.queue.checkpoints(job.id), {})

    def test_invalid_result_is_permanent_failure(self):
        self.enqueue([{"id": "a", "kind": "work"}])
        result = Runner(self.queue, {"work": lambda config, inputs: []}).run_once("w")
        self.assertEqual(result.state, "dead")
        self.assertIn("ValidationError", result.last_error)

    def test_validation_error_is_not_automatically_retried(self):
        self.enqueue([{"id": "a", "kind": "work"}])

        def fail(config, inputs):
            raise ValidationError("configuration cannot succeed")

        self.assertEqual(Runner(self.queue, {"work": fail}).run_once("w").state, "dead")

    def test_cancellation_during_handler_blocks_checkpoint_and_final_result(self):
        job = self.enqueue([{"id": "a", "kind": "work"}])

        def cancel(config, inputs):
            self.queue.cancel(job.id)
            return {"artifact": "unreferenced"}

        result = Runner(self.queue, {"work": cancel}).run_once("w")
        self.assertEqual(result.state, "cancelled")
        self.assertIsNone(result.result)
        self.assertEqual(self.queue.checkpoints(job.id), {})

    def test_expiry_during_handler_leaves_no_published_result(self):
        job = self.enqueue([{"id": "a", "kind": "work"}])

        def slow(config, inputs):
            self.now = 10
            return {"artifact": "unreferenced"}

        result = Runner(self.queue, {"work": slow}).run_once("w", lease_seconds=5)
        self.assertEqual(result.state, "running")
        self.assertEqual(self.queue.checkpoints(job.id), {})
        self.assertIsNone(result.result)
        self.queue.recover(now=10)
        self.assertEqual(self.queue.get(job.id).state, "pending")

    def test_interrupt_propagates_and_preserves_recoverable_lease(self):
        job = self.enqueue([{"id": "a", "kind": "work"}])

        def interrupt(config, inputs):
            raise KeyboardInterrupt()

        with self.assertRaises(KeyboardInterrupt):
            Runner(self.queue, {"work": interrupt}).run_once("w", lease_seconds=5)
        self.assertEqual(self.queue.get(job.id).state, "running")
        self.queue.recover(now=5)
        self.assertEqual(self.queue.get(job.id).state, "pending")

    def test_expired_failure_cannot_replace_new_worker_state(self):
        job = self.enqueue([{"id": "a", "kind": "work"}])

        def obsolete(config, inputs):
            self.now = 5
            self.queue.claim("replacement", now=5)
            raise OSError("obsolete worker failure")

        result = Runner(self.queue, {"work": obsolete}).run_once("old", lease_seconds=5)
        self.assertEqual(result.state, "running")
        self.assertEqual(result.attempts, 2)
        self.assertNotIn("obsolete", result.last_error or "")
        self.assertEqual(self.queue.get(job.id).generation, 2)

    def test_failed_work_exhausts_budget_without_sleep(self):
        self.enqueue(
            [{"id": "a", "kind": "work"}], RetryPolicy(max_attempts=2, base_delay=0)
        )

        def fail(config, inputs):
            raise OSError("retryable")

        runner = Runner(self.queue, {"work": fail})
        self.assertEqual(runner.run_once("w").state, "pending")
        self.assertEqual(runner.run_once("w").state, "dead")
        self.assertIsNone(runner.run_once("w"))
