"""JSON admission limits apply to bytes read, including growth after metadata checks."""

import argparse
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from batchledger.commands.storage import store_records
from batchledger.commands.transform import apply_transform
from batchledger.errors import ValidationError
from batchledger.input_files import read_json_file
from batchledger.storage.config import WorkspaceConfig


class JsonInputLimitTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / "input.json"

    def test_exact_byte_budget_accepts_unicode_and_one_less_rejects(self):
        raw = '{"name":"中文"}'.encode("utf-8")
        self.path.write_bytes(raw)
        self.assertEqual(
            read_json_file(self.path, len(raw), "too large"), {"name": "中文"}
        )
        with self.assertRaisesRegex(ValidationError, "too large"):
            read_json_file(self.path, len(raw) - 1, "too large")

    def test_read_is_bounded_and_stream_closed_on_oversize(self):
        class ObservedStream(io.BytesIO):
            def read(self, size=-1):
                self.requested = size
                return super().read(size)

        stream = ObservedStream(b" " * 100)
        with patch.object(Path, "open", return_value=stream):
            with self.assertRaisesRegex(ValidationError, "too large"):
                read_json_file(self.path, 10, "too large")
        self.assertEqual(stream.requested, 11)
        self.assertTrue(stream.closed)

    def test_invalid_json_contracts_remain_strict(self):
        for raw in (b"", b"[", b'{"a":1,"a":2}', b"NaN"):
            self.path.write_bytes(raw)
            with self.subTest(raw=raw), self.assertRaises(ValidationError):
                read_json_file(self.path, 100, "too large")

    def test_utf8_and_missing_file_keep_io_errors(self):
        with self.assertRaises(FileNotFoundError):
            read_json_file(self.path, 10, "too large")
        self.path.write_bytes(b"\xff")
        with self.assertRaises(UnicodeDecodeError):
            read_json_file(self.path, 10, "too large")

    def test_invalid_budget_fails_before_file_io(self):
        for budget in (0, -1, True, None, 1.5):
            with self.subTest(budget=budget), self.assertRaises(ValidationError):
                read_json_file(self.path, budget, "too large")

    def test_store_and_transform_reject_actual_oversize_before_opening_workspace(self):
        absent = self.root / "workspace"
        for command, limit, field in (
            (store_records, 16 * 1048576, "input"),
            (apply_transform, 8 * 1048576, "plan"),
        ):
            with self.subTest(command=command.__name__):
                self.path.write_bytes(b" " * (limit + 1))
                args = argparse.Namespace(
                    workspace=absent,
                    name="output",
                    reference="source",
                    parent=None,
                    **{field: self.path},
                )
                with patch.object(
                    Path, "stat", side_effect=AssertionError("must not rely on stat")
                ):
                    with self.assertRaisesRegex(ValidationError, "MiB"):
                        command(args)
                self.assertFalse(absent.exists())

    def test_workspace_configuration_bounds_actual_bytes_without_stat(self):
        self.path.write_bytes(b" " * 65537)
        with patch.object(
            Path, "stat", side_effect=AssertionError("must not rely on stat")
        ):
            with self.assertRaisesRegex(ValidationError, "64 KiB"):
                WorkspaceConfig.load(self.path)

    def test_valid_configuration_keeps_existing_defaults(self):
        self.path.write_text('{"busy_timeout_ms":100}', encoding="utf-8")
        loaded = WorkspaceConfig.load(self.path)
        self.assertEqual(loaded.busy_timeout_ms, 100)
        self.assertEqual(loaded.max_record_bytes, WorkspaceConfig().max_record_bytes)
