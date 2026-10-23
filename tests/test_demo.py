"""Exercise the shipped examples through real services and the offline CLI."""

import json
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from batchledger.errors import ConflictError
from batchledger.pipeline import JobQueue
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
            self.assertEqual(result["pipeline"]["state"], "succeeded")
            self.assertEqual(result["pipeline"]["attempts"], 1)
            self.assertTrue(result["pipeline"]["idempotency_reused"])
            self.assertEqual(
                result["diff_counts"],
                {"added": 0, "removed": 1, "changed": 0, "unchanged": 4},
            )
            self.assertTrue(result["bundle_verification"]["verified"])
            self.assertEqual(
                result["bundle_verification"]["dataset_id"],
                result["datasets"]["totals"],
            )
            self.assertEqual(
                result["bundle_verification"]["sha256"],
                result["delivery"]["sha256"],
            )
            self.assertTrue((destination / "delivery.zip").is_file())
            self.assertTrue(result["backup_verification"]["verified"])
            self.assertEqual(
                result["backup_verification"]["sha256"], result["backup"]["sha256"]
            )
            self.assertEqual(
                result["backup_verification"]["sha256"],
                hashlib.sha256(
                    (destination / "backup.sqlite3").read_bytes()
                ).hexdigest(),
            )
            self.assertFalse(result["quality_preview"]["passed"])
            self.assertEqual(result["quality_preview"]["counts"]["rejected"], 1)
            self.assertEqual(
                json.loads((destination / "quality-preview.json").read_text()),
                result["quality_preview"],
            )
            for replay in result["quality_replays"].values():
                self.assertTrue(replay["replayed"])
                self.assertTrue(replay["passed"])
            self.assertEqual(result["queue_status"]["states"]["succeeded"], 1)
            self.assertEqual(result["queue_status"]["pending"]["ready"], 0)
            preview = json.loads((destination / "pipeline-preview.json").read_text())
            self.assertEqual(preview["plan_hash"], result["pipeline"]["plan_hash"])
            self.assertEqual(
                result["jsonl_export"]["sha256"],
                hashlib.sha256((destination / "totals.jsonl").read_bytes()).hexdigest(),
            )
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
                queue = JobQueue(catalog.database)
                checkpoints = queue.checkpoints(result["pipeline"]["job_id"])
                self.assertEqual(
                    set(checkpoints), {"intake", "normalize", "quality", "totals"}
                )
                self.assertEqual(
                    checkpoints["totals"]["dataset_id"], result["datasets"]["totals"]
                )
                self.assertEqual(len(queue.list()), 1)
            exported = [
                json.loads(line)
                for line in (destination / "totals.jsonl").read_text().splitlines()
            ]
            self.assertEqual(exported, expected)
            self.assertEqual(
                json.loads((destination / "result.json").read_text()), result
            )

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
            self.assertEqual(
                (left / "totals.jsonl").read_bytes(),
                (right / "totals.jsonl").read_bytes(),
            )

    def test_zipapp_executes_the_shipped_plan_and_verifies_without_workspace(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            application = build(ROOT, root / "batchledger.pyz")
            workspace = root / "workspace"

            def invoke(*arguments, target=workspace, expected_status=0):
                process = subprocess.run(
                    [
                        sys.executable,
                        "-S",
                        str(application),
                        "--workspace",
                        str(target),
                        *arguments,
                    ],
                    cwd=root,
                    env={
                        key: value
                        for key, value in os.environ.items()
                        if key != "PYTHONPATH"
                    },
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(process.returncode, expected_status, process.stderr)
                self.assertEqual(process.stderr, "")
                return json.loads(process.stdout)

            invoke("init")
            preflight = invoke(
                "pipeline-check", str(ROOT / "examples/pipeline-plan.json")
            )
            job = invoke(
                "pipeline-submit",
                str(ROOT / "examples/pipeline-plan.json"),
                "--key",
                "offline-demo",
                "--retry-delay",
                "0",
                "--expected-plan-hash",
                preflight["plan_hash"],
            )
            self.assertEqual(invoke("queue-status")["pending"]["ready"], 1)
            worked = invoke(
                "worker", "--id", "offline-worker", "--lease-seconds", "300"
            )
            self.assertEqual(worked["jobs"][0]["state"], "succeeded")
            completed = invoke("job", job["id"])
            steps = completed["result"]["steps"]
            self.assertEqual(invoke("queue-status")["states"]["succeeded"], 1)
            strict_definition = json.loads(
                (ROOT / "examples/quality-spec.json").read_text()
            )
            strict_definition["max_errors"] = 0
            strict_path = root / "strict.json"
            strict_path.write_text(json.dumps(strict_definition), encoding="utf-8")
            before_preview = invoke("summary")
            preview = invoke(
                "quality-check",
                steps["normalize"]["dataset_id"],
                str(strict_path),
                expected_status=8,
            )
            self.assertFalse(preview["passed"])
            self.assertEqual(invoke("summary"), before_preview)
            self.assertTrue(
                invoke("replay-quality", steps["quality"]["receipt_id"])["replayed"]
            )
            self.assertEqual(set(steps), {"intake", "normalize", "quality", "totals"})
            identity = steps["totals"]["dataset_id"]
            totals = invoke("rows", identity)["records"]
            self.assertEqual(sum(row["amount_cents"] for row in totals), 7000)
            package = root / "delivered.zip"
            exported = invoke("export", identity, str(package), "--csv")
            absent = root / "workspace-that-does-not-exist"
            verified = invoke("verify-bundle", str(package), target=absent)
            self.assertEqual(verified["sha256"], exported["sha256"])
            self.assertEqual(verified["rows"], 2)
            self.assertFalse(absent.exists())
            jsonl = root / "direct.jsonl"
            plain = invoke("export-jsonl", identity, str(jsonl))
            self.assertEqual(
                plain["sha256"], hashlib.sha256(jsonl.read_bytes()).hexdigest()
            )
            self.assertEqual(
                [json.loads(line) for line in jsonl.read_text().splitlines()], totals
            )
            snapshot = root / "backup.sqlite3"
            backup = invoke("backup", str(snapshot))
            checked_backup = invoke(
                "verify-backup",
                str(snapshot),
                "--sha256",
                backup["sha256"],
                target=absent,
            )
            self.assertTrue(checked_backup["verified"])
            self.assertEqual(checked_backup["sha256"], backup["sha256"])
            self.assertFalse(absent.exists())
            diff = invoke(
                "diff",
                steps["normalize"]["dataset_id"],
                steps["quality"]["dataset_id"],
                "--key",
                "order_id",
            )
            self.assertEqual(diff["counts"]["removed"], 1)

    def test_documented_strict_gate_reports_eight_for_typed_input(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "demo"
            result = run_demo(root)
            process = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "batchledger",
                    "--workspace",
                    result["workspace"],
                    "quality",
                    "typed",
                    "strict-check",
                    str(root / "strict-spec.json"),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(process.returncode, 8)
            self.assertFalse(json.loads(process.stdout)["passed"])
            self.assertEqual(process.stderr, "")
