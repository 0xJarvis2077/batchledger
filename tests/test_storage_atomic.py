from pathlib import Path
import tempfile
import unittest

from batchledger.errors import ConflictError
from batchledger.storage.atomic import atomic_writer, write_text


class AtomicTests(unittest.TestCase):
    def test_publish_and_conflict(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "out.txt"
            write_text(path, "first")
            with self.assertRaises(ConflictError):
                write_text(path, "second")
            self.assertEqual(path.read_text(), "first")
            write_text(path, "third", replace=True)
            self.assertEqual(path.read_text(), "third")
            self.assertEqual(list(Path(folder).iterdir()), [path])

    def test_failed_write_is_not_published(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "out.txt"
            with self.assertRaises(RuntimeError):
                with atomic_writer(path) as stream:
                    stream.write(b"partial")
                    raise RuntimeError("interruption")
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_does_not_replace_symlink(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "target"
            target.write_text("safe")
            link = Path(folder) / "link"
            link.symlink_to(target)
            with self.assertRaises(ConflictError):
                write_text(link, "changed", replace=True)
            self.assertEqual(target.read_text(), "safe")
