"""Exercise the shipped examples through real services and the offline CLI."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from batchledger.errors import ConflictError
from batchledger.storage.catalog import Catalog
from tools.build import build
from tools.demo import run_demo


ROOT = Path(__file__).resolve().parents[1]


class DemoTests(unittest.TestCase):
    def test_synthetic_flow_preserves_input_and_quarantines_one_bad_row(self):
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder) / "demo"
            result = run_demo(destination)
            self.assertEqual(result["counts"]["rows"], 5)
            self.assertEqual(result["counts"]["accepted"], 4)
            self.assertEqual(result["counts"]["rejected"], 1)
            self.assertEqual(result["counts"]["row_errors"], 1)
            self.assertTrue(result["quality_passed"])
            self.assertTrue(result["strict_passed"])
            self.assertTrue(result["verified"])
            expected = [
                {"region": "NORTH", "orders": 2, "units": 5, "amount_cents": 4000},
                {"region": "SOUTH", "orders": 2, "units": 5, "amount_cents": 3000},
            ]
            self.assertEqual(result["totals"], expected)
            with Catalog(Path(result["workspace"])) as catalog:
                raw = list(catalog.records("raw"))
                typed = list(catalog.records("typed"))
                rejected = list(catalog.records("quarantine"))
                self.assertEqual(raw[0]["order_id"], "001")
                self.assertEqual(raw[0]["quantity"], "2")
                self.assertEqual(typed[0]["quantity"], 2)
                self.assertEqual(rejected[0]["order_id"], "004")
                self.assertEqual(rejected[0]["quantity"], -2)
            exported = [
                json.loads(line)
                for line in (destination / "totals.jsonl").read_text().splitlines()
            ]
            self.assertEqual(exported, expected)
            self.assertEqual(json.loads((destination / "result.json").read_text()), result)

    def test_existing_destination_is_not_modified(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            marker = root / "keep.txt"
            marker.write_text("existing data", encoding="utf-8")
            with self.assertRaises(ConflictError):
                run_demo(root)
            self.assertEqual(list(root.iterdir()), [marker])
            self.assertEqual(marker.read_text(), "existing data")

    def test_separate_runs_have_equal_dataset_ids_and_jsonl(self):
        with tempfile.TemporaryDirectory() as folder:
            left, right = Path(folder) / "left", Path(folder) / "right"
            first, second = run_demo(left), run_demo(right)
            self.assertEqual(first["datasets"], second["datasets"])
            self.assertEqual((left / "totals.jsonl").read_bytes(),
                             (right / "totals.jsonl").read_bytes())

    def test_zipapp_reads_demo_without_site_packages(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            result = run_demo(root / "demo")
            application = build(ROOT, root / "batchledger.pyz")
            process = subprocess.run(
                [sys.executable, "-S", str(application), "--workspace",
                 result["workspace"], "rows", "totals"],
                cwd=root,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(json.loads(process.stdout)["records"], result["totals"])
            self.assertEqual(process.stderr, "")

    def test_documented_strict_gate_reports_eight_for_typed_input(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "demo"
            result = run_demo(root)
            process = subprocess.run(
                [sys.executable, "-m", "batchledger", "--workspace",
                 result["workspace"], "quality", "typed", "strict-check",
                 str(root / "strict-spec.json")],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(process.returncode, 8)
            self.assertFalse(json.loads(process.stdout)["passed"])
            self.assertEqual(process.stderr, "")
