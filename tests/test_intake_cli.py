from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

from batchledger.cli import main


class IntakeCommandTests(unittest.TestCase):
    def test_csv_profile_schema_and_failed_import(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            def command(*args):
                out, err = io.StringIO(), io.StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    status = main(["--workspace", str(root / "work"), *args])
                return status, json.loads(out.getvalue() or err.getvalue())

            self.assertEqual(command("init")[0], 0)
            source = root / "input.csv"
            source.write_text("id,name\n1,alpha\n2,beta\n", encoding="utf-8")
            status, item = command("ingest", "source", str(source))
            self.assertEqual(status, 0)
            self.assertEqual(item["row_count"], 2)
            status, profile = command("profile", item["id"])
            self.assertEqual(status, 0)
            self.assertEqual(profile["rows"], 2)
            self.assertEqual(profile["columns"][0]["types"], {"string": 2})
            status, schema = command("infer-schema", item["id"])
            self.assertEqual(status, 0)
            self.assertIn("fields", schema)
            status, error = command("ingest", "limited", str(source), "--max-rows", "1")
            self.assertEqual(status, 2)
            self.assertIn("error", error)
            self.assertEqual(command("summary")[1]["datasets"], 1)
