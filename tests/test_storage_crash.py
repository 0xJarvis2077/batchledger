from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from batchledger.storage.catalog import Catalog
from batchledger.storage.health import verify_catalog
from batchledger.storage.workspace import Workspace


class CrashRecoveryTests(unittest.TestCase):
    def test_killed_writer_never_publishes_partial_dataset(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            Workspace.initialize(root)
            program = """
import os, sys
from pathlib import Path
from batchledger.storage.catalog import Catalog
with Catalog(Path(sys.argv[1])) as catalog:
    def records():
        yield {"n": 1}
        os._exit(9)
    catalog.put("interrupted", records())
"""
            result = subprocess.run(
                [sys.executable, "-c", program, str(root)], capture_output=True
            )
            self.assertEqual(result.returncode, 9, result.stderr)
            with Catalog(root) as catalog:
                self.assertEqual(catalog.summary()["datasets"], 0)
                self.assertEqual(catalog.summary()["records"], 0)
                self.assertEqual(catalog.events(), [])
                self.assertTrue(verify_catalog(catalog)["verified"])

    def test_concurrent_duplicate_imports_publish_once(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            Workspace.initialize(root)

            def write(_: int) -> str:
                with Catalog(root) as catalog:
                    return catalog.put("shared", ({"n": n} for n in range(40))).id

            with ThreadPoolExecutor(max_workers=4) as pool:
                identities = list(pool.map(write, range(8)))
            self.assertEqual(len(set(identities)), 1)
            with Catalog(root) as catalog:
                self.assertEqual(catalog.summary()["datasets"], 1)
                self.assertEqual(catalog.summary()["audit_events"], 1)
                self.assertEqual(verify_catalog(catalog)["records"], 40)
