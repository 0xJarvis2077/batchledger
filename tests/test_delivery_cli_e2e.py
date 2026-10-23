"""Exercise the public module entrypoint across independent offline processes."""

import csv
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile


REPOSITORY = Path(__file__).resolve().parents[1]


class DeliveryModuleTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.workspace = self.root / "workspace"

    def process(self, *arguments, workspace=None):
        return subprocess.run(
            [
                sys.executable,
                "-S",
                "-m",
                "batchledger",
                "--workspace",
                str(self.workspace if workspace is None else workspace),
                *map(str, arguments),
            ],
            cwd=REPOSITORY,
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=30,
            check=False,
        )

    def command(self, *arguments, status=0, workspace=None):
        result = self.process(*arguments, workspace=workspace)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        if status == 0:
            self.assertEqual(result.stderr, "")
            return json.loads(result.stdout)
        self.assertEqual(result.stdout, "")
        return json.loads(result.stderr)

    def store(self, name, records):
        source = self.root / f"{name}.json"
        source.write_text(json.dumps(records), encoding="utf-8")
        return self.command("store", name, source)["id"]

    def test_pipeline_result_can_be_delivered_and_verified_without_workspace(self):
        self.command("init")
        (self.root / "input.csv").write_text(
            "id,qty,note\na,2,=SUM(1)\nb,3,plain\n", encoding="utf-8"
        )
        definition = {
            "version": 1,
            "steps": [
                {
                    "id": "read",
                    "kind": "ingest",
                    "config": {"name": "raw", "path": "input.csv"},
                },
                {
                    "id": "cast",
                    "kind": "transform",
                    "depends_on": ["read"],
                    "config": {
                        "name": "typed",
                        "plan": {
                            "operations": [
                                {"op": "cast", "field": "qty", "to": "integer"}
                            ]
                        },
                    },
                },
                {
                    "id": "gate",
                    "kind": "quality",
                    "depends_on": ["cast"],
                    "config": {
                        "name": "checked",
                        "spec": {
                            "rules": [
                                {"id": "ids", "kind": "unique", "fields": ["id"]}
                            ],
                            "max_errors": 0,
                        },
                    },
                },
            ],
        }
        plan = self.root / "pipeline.json"
        plan.write_text(json.dumps(definition), encoding="utf-8")
        job = self.command("pipeline-submit", plan, "--key", "delivery-run")
        self.assertEqual(self.command("worker")["jobs"][0]["state"], "succeeded")
        steps = self.command("checkpoints", job["id"])["steps"]
        output = steps["gate"]["dataset_id"]
        self.assertTrue(
            self.command("replay-transform", steps["cast"]["dataset_id"])["replayed"]
        )
        destination = self.root / "delivery.zip"
        exported = self.command("export", output, destination, "--csv")
        verified = self.command(
            "verify-bundle", destination, workspace=self.root / "absent"
        )
        self.assertFalse((self.root / "absent").exists())
        self.assertEqual(exported["sha256"], verified["sha256"])
        self.assertEqual(verified["dataset_id"], output)
        self.assertEqual(verified["rows"], 2)
        with zipfile.ZipFile(destination) as archive:
            presentation = list(
                csv.DictReader(io.StringIO(archive.read("records.csv").decode()))
            )
        self.assertEqual(presentation[0]["note"], "'=SUM(1)")
        difference = self.command(
            "diff", steps["read"]["dataset_id"], output, "--key", "id"
        )
        self.assertEqual(
            difference["counts"],
            {"added": 0, "removed": 0, "changed": 2, "unchanged": 0},
        )
        self.assertEqual(difference["samples"]["changed"][0]["changed_fields"], ["qty"])

    def test_delivery_failure_statuses_do_not_publish_partial_results(self):
        self.command("init")
        reference = self.store("safe", [{"id": 1, "value": "sample"}])
        path = self.root / "delivery.zip"
        original = self.command("export", reference, path)
        self.assertEqual(
            self.command("export", reference, path, status=4)["error"], "conflict"
        )
        self.assertEqual(
            self.command("verify-bundle", path)["sha256"], original["sha256"]
        )
        for arguments, code in (
            (("verify-bundle", path, "--max-bytes", "1"), "integrity_error"),
            (("verify-bundle", path, "--max-rows", "0"), "validation_error"),
            (("diff", reference, reference, "--key", "absent"), "validation_error"),
        ):
            with self.subTest(arguments=arguments):
                status = 5 if code == "integrity_error" else 2
                self.assertEqual(self.command(*arguments, status=status)["error"], code)
        unknown = self.root / "unknown.zip"
        self.assertEqual(
            self.command("export", "unknown", unknown, status=3)["error"], "not_found"
        )
        self.assertFalse(unknown.exists())
        damaged = self.root / "damaged.zip"
        damaged.write_bytes(b"not a zip")
        self.assertEqual(
            self.command("verify-bundle", damaged, status=5)["error"], "integrity_error"
        )

    def test_verify_accepts_exported_checksum_without_opening_workspace(self):
        self.command("init")
        reference = self.store("pinned", [{"id": 1}])
        path = self.root / "delivery.zip"
        exported = self.command("export", reference, path)
        absent = self.root / "absent"
        verified = self.command(
            "verify-bundle", path, "--sha256", exported["sha256"], workspace=absent
        )
        self.assertTrue(verified["verified"])
        self.assertEqual(verified["sha256"], exported["sha256"])
        self.assertEqual(verified["authenticity"], "not_authenticated")
        failure = self.command(
            "verify-bundle",
            path,
            "--sha256",
            "0" * 64,
            status=5,
            workspace=absent,
        )
        self.assertEqual(failure["error"], "integrity_error")
        self.assertFalse(absent.exists())

    def test_bad_expected_checksum_is_a_validation_error_before_file_access(self):
        failure = self.command(
            "verify-bundle",
            self.root / "absent.zip",
            "--sha256",
            "invalid",
            status=2,
        )
        self.assertEqual(failure["error"], "validation_error")
        self.assertIn("expected_sha256", failure["message"])
        self.assertFalse(self.workspace.exists())

    def test_formula_header_collision_fails_closed_at_public_entrypoint(self):
        self.command("init")
        reference = self.store("ambiguous", [{"=name": 1, "'=name": 2}])
        path = self.root / "ambiguous.zip"
        self.assertEqual(
            self.command("export", reference, path, "--csv", status=2)["error"],
            "validation_error",
        )
        self.assertFalse(path.exists())
        self.assertFalse(list(self.root.glob(".batchledger-delivery-*")))
        self.command("export", reference, path)
        self.assertTrue(self.command("verify-bundle", path)["verified"])

    def test_composite_diff_counts_remain_exact_with_no_samples(self):
        self.command("init")
        left = self.store("left", [{"region": "a", "id": 1, "value": 1}])
        right = self.store(
            "right",
            [
                {"region": "a", "id": 1, "value": 2},
                {"region": "b", "id": 1, "value": 1},
            ],
        )
        result = self.command(
            "diff", left, right, "--key", "region", "--key", "id", "--sample-limit", "0"
        )
        self.assertEqual(result["counts"]["added"], 1)
        self.assertEqual(result["counts"]["changed"], 1)
        self.assertTrue(all(not values for values in result["samples"].values()))
        self.assertEqual(result["omitted_samples"], result["counts"])

    def test_public_help_exposes_commands_and_formula_escape_default(self):
        result = self.process("--help")
        self.assertEqual(result.returncode, 0)
        public_help = result.stdout
        for command in ("export", "verify-bundle", "diff"):
            self.assertIn(command, public_help)
            result = self.process(command, "--help")
            self.assertEqual(result.returncode, 0)
            self.assertEqual(result.stderr, "")
        help_text = self.process("export", "--help").stdout
        self.assertIn("--allow-formulas", help_text)
        self.assertIn("default escapes", help_text)
        missing_key = self.process("diff", "left", "right")
        self.assertEqual(missing_key.returncode, 2)
        self.assertIn("--key", missing_key.stderr)
        self.assertFalse(self.workspace.exists())
