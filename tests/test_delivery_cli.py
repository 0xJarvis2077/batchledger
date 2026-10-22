"""Command adapters expose stable options without owning domain decisions."""

import argparse
import contextlib
import io
from pathlib import Path
import tempfile
import unittest

from batchledger.commands.delivery import register
from batchledger.errors import ConflictError, IntegrityError, ValidationError
from batchledger.storage import Catalog, Workspace


class DeliveryCommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.workspace = self.root / "workspace"
        Workspace.initialize(self.workspace)
        with Catalog(self.workspace) as catalog:
            self.first = catalog.put("before", [{"id": 1, "value": "=1+1"}])
            self.second = catalog.put("after", [{"id": 1, "value": "safe"}, {"id": 2}])
        self.parser = argparse.ArgumentParser()
        self.parser.add_argument("--workspace", type=Path, default=self.workspace)
        register(self.parser.add_subparsers(dest="command", required=True))

    def run_command(self, *argv):
        args = self.parser.parse_args(argv)
        return args.handler(args)

    def test_export_verify_and_diff_business_flow(self):
        path = self.root / "delivery.zip"
        exported = self.run_command("export", self.second.id, str(path), "--csv")
        verified = self.run_command("verify-bundle", str(path))
        compared = self.run_command(
            "diff", self.first.id, self.second.id, "--key", "id"
        )
        self.assertEqual(exported["sha256"], verified["sha256"])
        self.assertEqual(verified["rows"], 2)
        self.assertEqual(compared["counts"]["added"], 1)
        self.assertEqual(compared["counts"]["changed"], 1)

    def test_verify_does_not_open_workspace(self):
        path = self.root / "delivery.zip"
        self.run_command("export", self.first.id, str(path))
        result = self.run_command(
            "--workspace", str(self.root / "missing"), "verify-bundle", str(path)
        )
        self.assertTrue(result["verified"])
        self.assertFalse((self.root / "missing").exists())

    def test_explicit_columns_and_formula_policy(self):
        path = self.root / "presentation.zip"
        self.run_command(
            "export",
            self.first.id,
            str(path),
            "--csv",
            "--column",
            "value",
            "--column",
            "id",
            "--allow-formulas",
        )
        self.assertTrue(self.run_command("verify-bundle", str(path))["verified"])

    def test_no_overwrite_and_invalid_option_errors_propagate(self):
        path = self.root / "bundle.zip"
        self.run_command("export", self.first.id, str(path))
        with self.assertRaises(ConflictError):
            self.run_command("export", self.first.id, str(path))
        with self.assertRaises(ValidationError):
            self.run_command(
                "export", self.first.id, str(self.root / "bad.zip"), "--column", "id"
            )

    def test_verify_limits_are_exposed(self):
        path = self.root / "bundle.zip"
        self.run_command("export", self.first.id, str(path))
        with self.assertRaises(IntegrityError):
            self.run_command("verify-bundle", str(path), "--max-bytes", "10")
        with self.assertRaises(ValidationError):
            self.run_command("verify-bundle", str(path), "--max-rows", "0")

    def test_diff_counts_only_and_resource_limits(self):
        result = self.run_command(
            "diff", self.first.id, self.second.id, "--key", "id", "--sample-limit", "0"
        )
        self.assertEqual(result["samples"]["added"], [])
        with self.assertRaises(ValidationError):
            self.run_command(
                "diff",
                self.first.id,
                self.second.id,
                "--key",
                "id",
                "--max-index-bytes",
                "1",
            )

    def test_diff_requires_a_key_and_help_describes_formula_policy(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.parser.parse_args(["diff", self.first.id, self.second.id])
        output = io.StringIO()
        with contextlib.redirect_stdout(output), self.assertRaises(SystemExit):
            self.parser.parse_args(["export", "--help"])
        self.assertIn("--allow-formulas", output.getvalue())
