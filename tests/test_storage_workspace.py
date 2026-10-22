from pathlib import Path
import tempfile
import unittest

from batchledger.errors import ConflictError, NotFoundError
from batchledger.storage.config import WorkspaceConfig
from batchledger.storage.workspace import Workspace


class WorkspaceTests(unittest.TestCase):
    def test_requires_explicit_initialization(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(NotFoundError):
                Workspace(Path(folder))

    def test_idempotent_init_and_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "work"
            one = Workspace.initialize(path, WorkspaceConfig(max_dataset_rows=10))
            two = Workspace.initialize(path)
            self.assertEqual(one.config, two.config)
            with self.assertRaises(ConflictError):
                Workspace.initialize(path, WorkspaceConfig(max_dataset_rows=11))

    def test_refuse_unmanaged_catalog(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            (path / "catalog.sqlite3").write_bytes(b"unmanaged")
            with self.assertRaises(ConflictError):
                Workspace.initialize(path)

    def test_refuse_symlink_root(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            (path / "actual").mkdir()
            (path / "link").symlink_to(path / "actual", target_is_directory=True)
            with self.assertRaises(ConflictError):
                Workspace.initialize(path / "link")
