import unittest
from pathlib import Path
import tempfile

from batchledger.errors import ValidationError
from batchledger.storage.config import WorkspaceConfig


class ConfigTests(unittest.TestCase):
    def test_default_roundtrip(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            path.write_text(WorkspaceConfig().to_json(), encoding="utf-8")
            self.assertEqual(WorkspaceConfig.load(path), WorkspaceConfig())

    def test_rejects_unknown_fields_and_non_objects(self):
        for value in ({"typo": 1}, [], None, {"version": 2}):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                WorkspaceConfig.from_dict(value)

    def test_bounds(self):
        for field, value in (
            ("busy_timeout_ms", -1),
            ("busy_timeout_ms", True),
            ("max_record_bytes", 1),
            ("max_dataset_rows", 0),
            ("max_metadata_bytes", 2**30),
        ):
            with self.subTest(field=field), self.assertRaises(ValidationError):
                WorkspaceConfig.from_dict({field: value})

    def test_rejects_oversized_config(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            path.write_text(" " * 65537, encoding="utf-8")
            with self.assertRaises(ValidationError):
                WorkspaceConfig.load(path)
