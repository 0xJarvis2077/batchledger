"""Preview pinned plans through the public CLI without creating jobs or artifacts."""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from batchledger.cli import main
from batchledger.codec import digest
from batchledger.storage import Catalog, Workspace


class PipelinePreflightTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.workspace = self.root / "workspace"
        Workspace.initialize(self.workspace)
        self.source = self.root / "input.csv"
        self.source.write_text("id,qty\na,2\n", encoding="utf-8")
        self.path = self.root / "plan.json"
        self.definition = {
            "version": 1,
            "steps": [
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
                    "id": "read",
                    "kind": "ingest",
                    "config": {"name": "raw", "path": "input.csv"},
                },
            ],
        }
        self.write_plan()

    def write_plan(self):
        self.path.write_text(json.dumps(self.definition), encoding="utf-8")

    def invoke(self, *arguments):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            status = main(["--workspace", str(self.workspace), *map(str, arguments)])
        if status:
            self.assertEqual(output.getvalue(), "")
        else:
            self.assertEqual(errors.getvalue(), "")
        return status, json.loads(output.getvalue() or errors.getvalue())

    def inventory(self):
        with Catalog(self.workspace) as catalog:
            tables = [
                row[0]
                for row in catalog.database.connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
                )
            ]
            return tables, catalog.summary(), catalog.events()

    def test_preview_resolves_and_hashes_inputs_without_adding_tables_or_artifacts(
        self,
    ):
        before = self.inventory()
        status, checked = self.invoke("pipeline-check", self.path)
        self.assertEqual(status, 0, checked)
        self.assertTrue(checked["valid"])
        self.assertEqual(checked["ordered_steps"], ["read", "cast"])
        self.assertEqual(checked["plan_hash"], digest(checked["plan"]))
        source = checked["plan"]["steps"][1]["config"]
        self.assertEqual(source["path"], str(self.source.resolve()))
        self.assertEqual(
            source["source_sha256"],
            hashlib.sha256(self.source.read_bytes()).hexdigest(),
        )
        self.assertEqual(self.inventory(), before)

    def test_submission_uses_the_same_prepared_plan_as_preflight(self):
        status, checked = self.invoke("pipeline-check", self.path)
        self.assertEqual(status, 0)
        status, job = self.invoke("pipeline-submit", self.path, "--key", "previewed")
        self.assertEqual(status, 0, job)
        self.assertEqual(job["plan"], checked["plan"])
        status, work = self.invoke("worker")
        self.assertEqual(status, 0)
        self.assertEqual(work["jobs"][0]["state"], "succeeded")

    def test_explicit_alias_is_pinned_without_mutating_its_revision(self):
        with Catalog(self.workspace) as catalog:
            dataset = catalog.put("source", [{"qty": "2"}])
            catalog.aliases.set("current", dataset.id)
        self.definition["steps"] = [
            {
                "id": "cast",
                "kind": "transform",
                "config": {
                    "name": "typed",
                    "source": "current",
                    "plan": {
                        "operations": [{"op": "cast", "field": "qty", "to": "integer"}]
                    },
                },
            }
        ]
        self.write_plan()
        before = self.inventory()
        status, checked = self.invoke("pipeline-check", self.path)
        self.assertEqual(status, 0, checked)
        self.assertEqual(checked["plan"]["steps"][0]["config"]["source"], dataset.id)
        self.assertEqual(self.inventory(), before)
        with Catalog(self.workspace) as catalog:
            self.assertEqual(catalog.aliases.get("current").revision, 1)

    def test_invalid_dependency_fails_without_creating_a_queue(self):
        self.definition["steps"][0]["depends_on"] = ["unknown"]
        self.write_plan()
        before = self.inventory()
        status, error = self.invoke("pipeline-check", self.path)
        self.assertEqual(status, 2)
        self.assertEqual(error["error"], "validation_error")
        self.assertEqual(self.inventory(), before)

    def test_both_commands_reject_oversized_or_malformed_files_without_publication(
        self,
    ):
        for raw in (b"[", b" " * (8 * 1048576 + 1)):
            self.path.write_bytes(raw)
            before = self.inventory()
            for arguments in (
                ("pipeline-check", self.path),
                ("pipeline-submit", self.path, "--key", "invalid"),
            ):
                with self.subTest(size=len(raw), command=arguments[0]):
                    status, error = self.invoke(*arguments)
                    self.assertEqual(status, 2)
                    self.assertEqual(error["error"], "validation_error")
            self.assertEqual(self.inventory(), before)
