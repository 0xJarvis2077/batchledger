"""Independent processes and connections cannot double-claim or duplicate requests."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Barrier
import unittest

from batchledger.pipeline import JobQueue
from batchledger.storage.database import Database


CLAIM_SCRIPT = """
import json, sys
from pathlib import Path
from batchledger.pipeline import JobQueue
from batchledger.storage.database import Database
with Database(Path(sys.argv[1])) as database:
    queue = JobQueue(database)
    lease = queue.claim(sys.argv[2], now=0, lease_seconds=30)
    print(json.dumps(None if lease is None else {'id': lease.job_id, 'token': lease.token}))
"""

ENQUEUE_SCRIPT = """
import sys
from pathlib import Path
from batchledger.pipeline import JobQueue
from batchledger.storage.database import Database
plan = {'version': 1, 'steps': [{'id': 'work', 'kind': 'noop'}]}
with Database(Path(sys.argv[1])) as database:
    print(JobQueue(database).enqueue(plan, 'same-request', now=0).id)
"""


class ConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "catalog.db"
        self.database = Database(self.path)
        self.addCleanup(self.database.close)
        self.queue = JobQueue(self.database)
        self.plan = {"version": 1, "steps": [{"id": "work", "kind": "noop"}]}
        self.root = Path(__file__).resolve().parents[1]

    def processes(self, script, count):
        processes = []
        for index in range(count):
            process = subprocess.Popen(
                [sys.executable, "-c", script, str(self.path), f"worker-{index}"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                cwd=self.root,
            )
            processes.append(process)
            self.addCleanup(
                lambda item=process: item.kill() if item.poll() is None else None
            )
        outputs = []
        for process in processes:
            output, error = process.communicate(timeout=20)
            self.assertEqual(process.returncode, 0, error)
            outputs.append(output.strip())
        return outputs

    def test_processes_compete_for_one_lease(self):
        job = self.queue.enqueue(self.plan, "one", now=0)
        results = [json.loads(output) for output in self.processes(CLAIM_SCRIPT, 4)]
        winners = [result for result in results if result is not None]
        self.assertEqual(len(winners), 1)
        self.assertEqual(winners[0]["id"], job.id)
        self.assertEqual(self.queue.get(job.id).attempts, 1)
        self.assertEqual(
            [event.kind for event in self.queue.events(job.id)].count("claimed"), 1
        )

    def test_processes_admit_one_idempotent_request(self):
        results = self.processes(ENQUEUE_SCRIPT, 4)
        self.assertEqual(len(set(results)), 1)
        self.assertEqual(len(self.queue.list()), 1)
        self.assertEqual(len(self.queue.events(results[0])), 1)

    def test_simultaneous_thread_connections_receive_distinct_jobs(self):
        expected = {
            self.queue.enqueue(self.plan, f"request-{index}", now=0).id
            for index in range(6)
        }
        barrier = Barrier(6)

        def claim(index):
            with Database(self.path) as database:
                queue = JobQueue(database)
                barrier.wait(timeout=10)
                return queue.claim(f"worker-{index}", now=0).job_id

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(claim, range(6)))
        self.assertEqual(set(results), expected)
        self.assertEqual(len(results), len(set(results)))

    def test_cancel_racing_with_checkpoint_has_one_serialized_outcome(self):
        job = self.queue.enqueue(self.plan, "one", now=0)
        lease = self.queue.claim("worker", now=0)
        barrier = Barrier(2)

        def cancel():
            with Database(self.path) as database:
                queue = JobQueue(database)
                barrier.wait(timeout=10)
                queue.cancel(job.id, now=1)

        def checkpoint():
            from batchledger.errors import LeaseError

            with Database(self.path) as database:
                queue = JobQueue(database)
                barrier.wait(timeout=10)
                try:
                    queue.checkpoint(lease, "work", {"id": "snapshot"}, now=1)
                    return True
                except LeaseError:
                    return False

        with ThreadPoolExecutor(max_workers=2) as pool:
            cancelled = pool.submit(cancel)
            publication = pool.submit(checkpoint)
            cancelled.result(timeout=10)
            published = publication.result(timeout=10)
        self.assertEqual(self.queue.get(job.id).state, "cancelled")
        self.assertIsNone(self.queue.get(job.id).result)
        self.assertEqual(bool(self.queue.checkpoints(job.id)), published)
        events = [event.kind for event in self.queue.events(job.id)]
        if published:
            self.assertLess(events.index("checkpointed"), events.index("cancelled"))

    def test_recovery_is_idempotent_across_connections(self):
        job = self.queue.enqueue(self.plan, "one", now=0)
        self.queue.claim("worker", now=0, lease_seconds=1)
        barrier = Barrier(2)

        def recover(_):
            with Database(self.path) as database:
                queue = JobQueue(database)
                barrier.wait(timeout=10)
                return queue.recover(now=1)

        with ThreadPoolExecutor(max_workers=2) as pool:
            recovered = list(pool.map(recover, range(2)))
        self.assertEqual(sum(recovered), 1)
        self.assertEqual(
            [event.kind for event in self.queue.events(job.id)].count("lease_expired"),
            1,
        )
