"""Hard process exits prove durable checkpoints and rollback of partial writes."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from batchledger.pipeline import JobQueue, RetryPolicy, Runner
from batchledger.storage.database import Database


CRASH_HANDLER_SCRIPT = """
import os, sys
from pathlib import Path
from batchledger.pipeline import JobQueue, Runner
from batchledger.storage.database import Database
with Database(Path(sys.argv[1])) as database:
    queue = JobQueue(database, clock=lambda: 0)
    def first(config, inputs):
        return {'dataset_id': 'durable-first-result'}
    def crash(config, inputs):
        os._exit(17)
    Runner(queue, {'first': first, 'second': crash}).run_once('crashing', lease_seconds=5)
"""

CRASH_TRANSACTION_SCRIPT = """
import os, sys
from pathlib import Path
from batchledger.pipeline import JobQueue
from batchledger.storage.database import Database
with Database(Path(sys.argv[1])) as database:
    queue = JobQueue(database)
    lease = queue.claim('crashing', now=0, lease_seconds=5)
    with database.transaction() as connection:
        connection.execute(
            'INSERT INTO pipeline_checkpoints VALUES (?,?,?,?,?)',
            (lease.job_id, 'first', '{"partial":true}', lease.generation, 1))
        os._exit(18)
"""


class CrashRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "catalog.db"
        self.database = Database(self.path)
        self.addCleanup(self.database.close)
        self.queue = JobQueue(self.database)
        self.plan = {
            "version": 1,
            "steps": [
                {"id": "first", "kind": "first"},
                {"id": "second", "kind": "second", "depends_on": ["first"]},
            ],
        }
        self.job = self.queue.enqueue(
            self.plan, "one", now=0, retry_policy=RetryPolicy(base_delay=0, max_delay=0)
        )

    def run_crasher(self, script):
        return subprocess.run(
            [sys.executable, "-c", script, str(self.path)],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
            timeout=20,
        )

    def test_completed_step_survives_worker_hard_exit(self):
        result = self.run_crasher(CRASH_HANDLER_SCRIPT)
        self.assertEqual(result.returncode, 17, result.stderr)
        self.assertEqual(self.queue.get(self.job.id).state, "running")
        self.assertEqual(
            self.queue.checkpoints(self.job.id),
            {"first": {"dataset_id": "durable-first-result"}},
        )
        calls = []

        def first(config, inputs):
            calls.append("unexpected rerun")
            return {}

        def second(config, inputs):
            calls.append("second")
            return {"dataset_id": inputs["first"]["dataset_id"]}

        runner = Runner(self.queue, {"first": first, "second": second}, clock=lambda: 5)
        completed = runner.run_once("replacement")
        self.assertEqual(completed.state, "succeeded")
        self.assertEqual(calls, ["second"])
        self.assertEqual(completed.attempts, 2)
        self.database.check()

    def test_uncommitted_checkpoint_is_rolled_back_after_hard_exit(self):
        result = self.run_crasher(CRASH_TRANSACTION_SCRIPT)
        self.assertEqual(result.returncode, 18, result.stderr)
        self.assertEqual(self.queue.checkpoints(self.job.id), {})
        calls = []

        def first(config, inputs):
            calls.append("first")
            return {"complete": True}

        def second(config, inputs):
            calls.append("second")
            return inputs["first"]

        completed = Runner(
            self.queue, {"first": first, "second": second}, clock=lambda: 5
        ).run_once("replacement")
        self.assertEqual(completed.state, "succeeded")
        self.assertEqual(calls, ["first", "second"])
        self.database.check()

    def test_future_clock_does_not_restore_an_exhausted_job_implicitly(self):
        self.run_crasher(CRASH_HANDLER_SCRIPT)
        self.queue.recover(now=5)
        lease = self.queue.claim("second-worker", now=5, lease_seconds=1)
        self.queue.recover(now=6)
        final = self.queue.claim("third-worker", now=6, lease_seconds=1)
        self.assertEqual((lease.attempt, final.attempt), (2, 3))
        self.queue.recover(now=7)
        self.assertEqual(self.queue.get(self.job.id).state, "dead")
        self.assertIsNone(self.queue.claim("later", now=1_000_000))
