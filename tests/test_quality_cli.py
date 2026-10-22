from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

from batchledger.cli import main
from batchledger.storage.catalog import Catalog
from batchledger.storage.workspace import Workspace


class QualityCommandTests(unittest.TestCase):
    def test_gate_failure_has_result_json_and_exit_eight(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            Workspace.initialize(root / "work")
            with Catalog(root / "work") as catalog:
                source = catalog.put("raw", [{"id": 1}, {}])
            spec = root / "spec.json"
            spec.write_text(
                json.dumps(
                    {
                        "rules": [{"id": "need-id", "kind": "required", "field": "id"}],
                        "max_errors": 0,
                    }
                )
            )
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                status = main(
                    [
                        "--workspace",
                        str(root / "work"),
                        "quality",
                        source.id,
                        "gate",
                        str(spec),
                    ]
                )
            self.assertEqual(status, 8)
            self.assertEqual(err.getvalue(), "")
            result = json.loads(out.getvalue())
            self.assertFalse(result["passed"])
            self.assertEqual(result["counts"]["rejected"], 1)
            output = io.StringIO()
            with redirect_stdout(output):
                status = main(
                    [
                        "--workspace",
                        str(root / "work"),
                        "quality-report",
                        result["report_id"],
                    ]
                )
            self.assertEqual(status, 0)
            self.assertEqual(json.loads(output.getvalue())["issues"][0]["row"], 2)
