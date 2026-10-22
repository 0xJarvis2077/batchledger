from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

from batchledger.cli import main


class StorageCommandTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.workspace = self.root / "workspace"

    def invoke(self, *arguments, workspace=None):
        output = io.StringIO()
        errors = io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            status = main(["--workspace", str(workspace or self.workspace), *arguments])
        text = output.getvalue() if status == 0 else errors.getvalue()
        return status, json.loads(text)

    def populate(self):
        self.assertEqual(self.invoke("init")[0], 0)
        source = self.root / "source.json"
        source.write_text('[{"id":1},{"id":2},{"id":3}]', encoding="utf-8")
        status, item = self.invoke("store", "input", str(source))
        self.assertEqual(status, 0)
        return item

    def test_cli_persists_across_invocations(self):
        item = self.populate()
        self.assertEqual(self.invoke("show", item["id"])[1], item)
        listed = self.invoke("list", "--name", "input")[1]
        self.assertEqual(listed["datasets"], [item])
        self.assertEqual(self.invoke("summary")[1]["records"], 3)
        self.assertTrue(self.invoke("verify")[1]["verified"])

    def test_record_cursor_contract(self):
        item = self.populate()
        page = self.invoke("rows", item["id"], "--limit", "2")[1]
        self.assertEqual(page, {"records": [{"id": 1}, {"id": 2}], "next_after": 1})
        next_page = self.invoke("rows", item["id"], "--after", "1", "--limit", "2")[1]
        self.assertEqual(next_page, {"records": [{"id": 3}], "next_after": None})

    def test_alias_conflict_is_structured(self):
        item = self.populate()
        self.assertEqual(self.invoke("alias", "latest", item["id"])[1]["revision"], 1)
        self.assertEqual(self.invoke("show", "latest")[1]["id"], item["id"])
        status, error = self.invoke("alias", "latest", item["id"])
        self.assertEqual(status, 4)
        self.assertEqual(error["error"], "conflict")
        self.assertEqual(
            self.invoke("alias", "latest", item["id"], "--expected-revision", "1")[1][
                "revision"
            ],
            2,
        )

    def test_lineage_and_audit(self):
        parent = self.populate()
        source = self.root / "source.json"
        child = self.invoke("store", "child", str(source), "--parent", parent["id"])[1]
        ancestors = self.invoke("lineage", child["id"])[1]["lineage"]
        self.assertEqual(
            [item["id"] for item in ancestors], [child["id"], parent["id"]]
        )
        events = self.invoke("audit", "--limit", "1")[1]["events"]
        self.assertEqual(events[0]["event"], "dataset.created")

    def test_backup_restore_commands(self):
        item = self.populate()
        destination = self.root / "snapshot.sqlite3"
        status, result = self.invoke("backup", str(destination))
        self.assertEqual(status, 0)
        restored = self.root / "restored"
        status, value = self.invoke(
            "restore",
            str(destination),
            "--sha256",
            result["sha256"],
            workspace=restored,
        )
        self.assertEqual(status, 0)
        self.assertTrue(value["restored"])
        self.assertEqual(self.invoke("show", item["id"], workspace=restored)[1], item)

    def test_missing_workspace_is_read_only_error(self):
        status, value = self.invoke("list")
        self.assertEqual(status, 3)
        self.assertEqual(value["error"], "not_found")
        self.assertFalse(self.workspace.exists())

    def test_invalid_store_does_not_publish(self):
        self.invoke("init")
        source = self.root / "invalid.json"
        source.write_text('{"not":"an array"}', encoding="utf-8")
        status, error = self.invoke("store", "input", str(source))
        self.assertEqual(status, 2)
        self.assertEqual(error["error"], "validation_error")
        self.assertEqual(self.invoke("list")[1]["datasets"], [])

    def test_missing_input_is_io_error(self):
        self.invoke("init")
        status, value = self.invoke("store", "input", str(self.root / "missing.json"))
        self.assertEqual(status, 7)
        self.assertEqual(value["error"], "io_error")

    def test_query_bounds_return_validation_error(self):
        item = self.populate()
        for arguments in (
            ("rows", item["id"], "--limit", "0"),
            ("list", "--limit", "-1"),
            ("audit", "--after", "-1"),
        ):
            with self.subTest(arguments=arguments):
                self.assertEqual(self.invoke(*arguments)[0], 2)
