import ctypes
import errno
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from batchledger.errors import ConflictError
from batchledger.storage.atomic import atomic_writer, publish_directory, write_text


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

    def test_directory_publish_refuses_existing_file_and_symlink(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source"
            source.mkdir()
            destination = root / "destination"
            destination.write_text("keep")
            with self.assertRaises(ConflictError):
                publish_directory(source, destination)
            self.assertEqual(destination.read_text(), "keep")
            destination.unlink()
            destination.symlink_to(root / "missing")
            with self.assertRaises(ConflictError):
                publish_directory(source, destination)
            self.assertTrue(destination.is_symlink())
            self.assertTrue(source.is_dir())

    @unittest.skipIf(os.name == "nt", "POSIX native rename selection")
    def test_unsupported_platform_fails_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source"
            source.mkdir()
            with patch("batchledger.storage.atomic.sys.platform", "unsupported"):
                with self.assertRaises(OSError) as caught:
                    publish_directory(source, root / "destination")
            self.assertEqual(caught.exception.errno, errno.ENOTSUP)
            self.assertTrue(source.is_dir())
            self.assertFalse((root / "destination").exists())

    @unittest.skipIf(os.name == "nt", "POSIX native rename selection")
    def test_unsupported_filesystem_fails_closed(self):
        native = Mock()
        native.renameat2.return_value = -1
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source"
            source.mkdir()
            with (
                patch("batchledger.storage.atomic.sys.platform", "linux"),
                patch("batchledger.storage.atomic.ctypes.CDLL", return_value=native),
                patch(
                    "batchledger.storage.atomic.ctypes.get_errno",
                    return_value=errno.EOPNOTSUPP,
                ),
            ):
                with self.assertRaises(OSError) as caught:
                    publish_directory(source, root / "destination")
            self.assertEqual(caught.exception.errno, errno.EOPNOTSUPP)
            native.renameat2.assert_called_once_with(
                -100, os.fsencode(source), -100, os.fsencode(root / "destination"), 1
            )
            self.assertEqual(native.renameat2.restype, ctypes.c_int)
            self.assertTrue(source.is_dir())
            self.assertFalse((root / "destination").exists())
