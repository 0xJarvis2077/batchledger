"""A submit-time source identity must gate publication inside the importer."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from batchledger.pipeline import JobQueue, RetryPolicy, Runner
from batchledger.services.intake import import_source
from batchledger.services.pipeline import builtin_handlers, prepare_plan
from batchledger.storage import Catalog, Workspace


class PipelineIntakePinTests(unittest.TestCase):
    def test_replacement_after_worker_preflight_never_publishes_or_checkpoints(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            Workspace.initialize(root / "work")
            source = root / "input.jsonl"
            source.write_bytes(b'{"id":1}\n')
            with Catalog(root / "work") as catalog:
                plan = prepare_plan(
                    catalog,
                    {
                        "version": 1,
                        "steps": [
                            {
                                "id": "read",
                                "kind": "ingest",
                                "config": {"name": "raw", "path": "input.jsonl"},
                            }
                        ],
                    },
                    root,
                )
                queue = JobQueue(catalog.database)
                submitted = queue.enqueue(
                    plan, "pin-race", retry_policy=RetryPolicy(max_attempts=1)
                )

                def replace_after_preflight(*args, **kwargs):
                    source.write_bytes(b'{"id":2}\n')
                    return import_source(*args, **kwargs)

                with patch(
                    "batchledger.services.pipeline.import_source",
                    replace_after_preflight,
                ):
                    job = Runner(queue, builtin_handlers(catalog)).run_once("worker")
                self.assertEqual(job.state, "dead")
                self.assertIn("expected checksum", job.last_error)
                self.assertEqual(queue.checkpoints(submitted.id), {})
                self.assertEqual(catalog.summary()["datasets"], 0)
                self.assertEqual(catalog.summary()["audit_events"], 0)
