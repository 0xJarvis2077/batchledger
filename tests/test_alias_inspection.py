"""Alias discovery exposes CAS state without advancing revisions or audit."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

from batchledger.cli import main, parser
from batchledger.errors import ValidationError
from batchledger.storage.aliases import AliasRepository
from batchledger.storage.catalog import Catalog
from batchledger.storage.database import Database
from batchledger.storage.datasets import DatasetRepository
from batchledger.storage.workspace import Workspace


class AliasPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.database = Database(Path(self.folder.name) / "catalog.sqlite3")
        self.addCleanup(self.database.close)
        self.aliases = AliasRepository(self.database)
        self.datasets = DatasetRepository(self.database)
        self.first = self.datasets.put("orders", [{"id": 1}])

    def populate(self):
        return {
            label: self.aliases.set(label, self.first.id)
            for label in ("zeta", "alpha", "Beta", "A")
        }

    def test_empty_page_has_no_continuation(self):
        self.assertEqual(self.aliases.list_page(), ([], None))

    def test_pages_preserve_binary_name_order_and_all_fields(self):
        values = self.populate()
        first, cursor = self.aliases.list_page(limit=2)
        self.assertEqual(first, [values["A"], values["Beta"]])
        self.assertEqual(cursor, "Beta")
        second, end = self.aliases.list_page(after=cursor, limit=2)
        self.assertEqual(second, [values["alpha"], values["zeta"]])
        self.assertIsNone(end)
        self.assertEqual(
            [item.to_dict() for item in first + second],
            [values[label].to_dict() for label in ("A", "Beta", "alpha", "zeta")],
        )

    def test_exact_full_page_and_exhausted_cursor_have_no_continuation(self):
        value = self.aliases.set("latest", self.first.id)
        self.assertEqual(self.aliases.list_page(limit=1), ([value], None))
        self.assertEqual(self.aliases.list_page(after="latest", limit=1), ([], None))

    def test_nonexistent_cursor_is_an_exclusive_name_boundary(self):
        values = self.populate()
        self.assertEqual(
            self.aliases.list_page(after="b", limit=1), ([values["zeta"]], None)
        )
        self.assertEqual(self.aliases.list_page(after="zzzz"), ([], None))

    def test_update_between_pages_changes_revision_without_moving_alias(self):
        self.populate()
        first, cursor = self.aliases.list_page(limit=2)
        second = self.datasets.put("orders", [{"id": 2}])
        updated = self.aliases.set("alpha", second.id, expected_revision=1)
        remaining, end = self.aliases.list_page(after=cursor, limit=2)
        self.assertEqual(
            [item.name for item in first + remaining], ["A", "Beta", "alpha", "zeta"]
        )
        self.assertEqual(remaining[0], updated)
        self.assertEqual(remaining[0].revision, 2)
        self.assertIsNone(end)

    def test_list_compatibility_still_returns_all_aliases(self):
        values = self.populate()
        self.assertEqual(
            self.aliases.list(),
            [values[label] for label in ("A", "Beta", "alpha", "zeta")],
        )
        self.assertEqual(
            self.aliases.list_page(limit=1000), (self.aliases.list(), None)
        )

    def test_invalid_cursor_values_are_validation_errors(self):
        for cursor in (
            None,
            False,
            0,
            [],
            "../alpha",
            " alpha",
            "1alpha",
            "a\n",
            "a" * 129,
        ):
            with self.subTest(cursor=cursor), self.assertRaises(ValidationError):
                self.aliases.list_page(after=cursor)

    def test_invalid_limits_are_validation_errors(self):
        for limit in (0, -1, 1001, True, 1.0, "2", None):
            with self.subTest(limit=limit), self.assertRaises(ValidationError):
                self.aliases.list_page(limit=limit)

    def test_inspection_does_not_change_catalog_or_audit(self):
        self.populate()
        aliases = self.aliases.list()
        events = list(self.database.connection.execute("SELECT * FROM audit"))
        changes = self.database.connection.total_changes
        for _ in range(2):
            values, cursor = self.aliases.list_page(limit=2)
            self.aliases.list_page(after=cursor)
            self.assertEqual(self.aliases.get(values[0].name), values[0])
        self.assertEqual(self.database.connection.total_changes, changes)
        self.assertEqual(self.aliases.list(), aliases)
        self.assertEqual(
            list(self.database.connection.execute("SELECT * FROM audit")), events
        )


class AliasInspectionCommandTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.workspace = Path(self.folder.name) / "workspace"
        Workspace.initialize(self.workspace)
        with Catalog(self.workspace) as catalog:
            self.dataset = catalog.put("orders", [{"id": 1}])

    def invoke(self, *arguments, workspace=None):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            status = main(["--workspace", str(workspace or self.workspace), *arguments])
        return status, output.getvalue(), errors.getvalue()

    def create_alias(self, label):
        status, output, errors = self.invoke("alias", label, self.dataset.id)
        self.assertEqual((status, errors), (0, ""))
        return json.loads(output)

    def test_empty_alias_list_and_parser_defaults(self):
        status, output, errors = self.invoke("aliases")
        self.assertEqual((status, errors), (0, ""))
        self.assertEqual(json.loads(output), {"aliases": [], "next_after": None})
        args = parser().parse_args(["aliases"])
        self.assertEqual((args.after, args.limit), ("", 100))

    def test_cli_pages_multiple_aliases_pointing_to_one_dataset(self):
        third = self.create_alias("third")
        first = self.create_alias("first")
        second = self.create_alias("second")
        status, output, errors = self.invoke("aliases", "--limit", "2", "--after", "")
        self.assertEqual((status, errors), (0, ""))
        self.assertEqual(
            json.loads(output), {"aliases": [first, second], "next_after": "second"}
        )
        status, output, errors = self.invoke(
            "aliases", "--limit", "1", "--after", "second"
        )
        self.assertEqual((status, errors), (0, ""))
        self.assertEqual(json.loads(output), {"aliases": [third], "next_after": None})

    def test_alias_show_provides_revision_for_compare_and_swap(self):
        original = self.create_alias("latest")
        with Catalog(self.workspace) as catalog:
            replacement = catalog.put("orders", [{"id": 2}])
        status, output, errors = self.invoke("alias-show", "latest")
        self.assertEqual((status, errors), (0, ""))
        self.assertEqual(json.loads(output), original)
        changed = self.invoke(
            "alias",
            "latest",
            replacement.id,
            "--expected-revision",
            str(json.loads(output)["revision"]),
        )
        self.assertEqual(changed[0], 0)
        status, output, errors = self.invoke("alias-show", "latest")
        self.assertEqual((status, errors), (0, ""))
        alias = json.loads(output)
        self.assertEqual(alias, json.loads(changed[1]))
        self.assertEqual((alias["dataset_id"], alias["revision"]), (replacement.id, 2))
        self.assertEqual(
            json.loads(self.invoke("show", "latest")[1]), replacement.to_dict()
        )

    def test_missing_alias_does_not_resolve_a_dataset_id(self):
        for label in ("missing", self.dataset.id):
            status, output, errors = self.invoke("alias-show", label)
            self.assertEqual((status, output), (3, ""))
            self.assertEqual(json.loads(errors)["error"], "not_found")

    def test_invalid_arguments_use_structured_validation_errors(self):
        for arguments in (
            ("aliases", "--limit", "0"),
            ("aliases", "--limit", "1001"),
            ("aliases", "--after", "../x"),
            ("alias-show", "invalid/name"),
        ):
            with self.subTest(arguments=arguments):
                status, output, errors = self.invoke(*arguments)
                self.assertEqual((status, output), (2, ""))
                self.assertEqual(json.loads(errors)["error"], "validation_error")

    def test_inspection_commands_do_not_append_events(self):
        alias = self.create_alias("latest")
        before = json.loads(self.invoke("audit")[1])
        for arguments in (("aliases",), ("alias-show", "latest")):
            self.assertEqual(self.invoke(*arguments)[0], 0)
        self.assertEqual(json.loads(self.invoke("audit")[1]), before)
        self.assertEqual(json.loads(self.invoke("alias-show", "latest")[1]), alias)

    def test_missing_workspace_is_not_created(self):
        missing = self.workspace.parent / "absent"
        for arguments in (("aliases",), ("alias-show", "latest")):
            status, output, errors = self.invoke(*arguments, workspace=missing)
            self.assertEqual((status, output), (3, ""))
            self.assertEqual(json.loads(errors)["error"], "not_found")
        self.assertFalse(missing.exists())

    def test_help_exposes_inspection_commands_and_cursor_bounds(self):
        for arguments, expected in (
            (["--help"], ("aliases", "alias-show")),
            (["aliases", "--help"], ("--after", "--limit", "1-1000")),
            (["alias-show", "--help"], ("CAS revision",)),
        ):
            with self.subTest(arguments=arguments):
                output = io.StringIO()
                with redirect_stdout(output), self.assertRaises(SystemExit) as raised:
                    main(arguments)
                self.assertEqual(raised.exception.code, 0)
                for text in expected:
                    self.assertIn(text, output.getvalue())
