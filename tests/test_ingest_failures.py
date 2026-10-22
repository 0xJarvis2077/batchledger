"""Failure boundaries remain domain errors and do not leak partially owned IO."""

import io
from pathlib import Path
import stat
import struct
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

from batchledger.ingest import IntakeError, IntakeLimitError, ReadOptions
from batchledger.ingest import fingerprint, inspect_archive, read_records
from batchledger.ingest.archive import admit_members
from batchledger.ingest.streams import LimitedReader


class FailureBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.path = self.root / "batch.csv"
        self.path.write_text("id\n1\n", encoding="utf8")

    def test_open_failure_is_translated(self):
        with patch.object(Path, "open", side_effect=PermissionError("blocked")):
            with self.assertRaises(IntakeError):
                list(read_records(self.path))
            with self.assertRaises(IntakeError):
                fingerprint(self.path)

    def test_source_growth_during_read_cannot_evade_initial_size_check(self):
        stream = io.BytesIO(b"id\n" + b"1\n" * 100)
        with patch.object(Path, "open", return_value=stream):
            with self.assertRaises(IntakeLimitError):
                list(read_records(self.path, ReadOptions(max_file_bytes=10)))
        self.assertTrue(stream.closed)

    def test_raw_reader_closes_once_when_closed_repeatedly(self):
        stream = io.BytesIO(b"x")
        reader = LimitedReader(stream, 2, "s")
        reader.close()
        reader.close()
        self.assertTrue(stream.closed)
        with self.assertRaises(ValueError):
            reader.readinto(bytearray(1))

    def test_zero_length_buffer_is_not_end_of_stream(self):
        with LimitedReader(io.BytesIO(b"x"), 1, "s") as reader:
            self.assertEqual(reader.readinto(bytearray()), 0)
            self.assertEqual(reader.read(), b"x")

    def test_archive_member_limit_is_independent_of_compressed_source_size(self):
        path = self.root / "large.zip"
        with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
            archive.writestr("data.csv", "id\n" + "x" * 10_000)
        self.assertLess(path.stat().st_size, 500)
        with self.assertRaisesRegex(IntakeLimitError, "member exceeds"):
            inspect_archive(
                path, ReadOptions(max_file_bytes=500, max_compression_ratio=1000)
            )

    def test_corrupt_directory_bounds_are_rejected(self):
        path = self.root / "bad.zip"
        with ZipFile(path, "w") as archive:
            archive.writestr("data.csv", "id\n1")
        data = bytearray(path.read_bytes())
        marker = data.rindex(b"PK\x05\x06")
        struct.pack_into("<L", data, marker + 16, len(data) + 100)
        path.write_bytes(data)
        with self.assertRaisesRegex(IntakeError, "outside"):
            inspect_archive(path)

    def test_archive_metadata_rejects_embedded_nul_and_inconsistent_directory(self):
        path = self.root / "metadata.zip"
        with ZipFile(path, "w") as archive:
            archive.writestr("data.csv", "id\n1")
        with ZipFile(path) as archive:
            info = archive.infolist()[0]
            info.orig_filename = "data\x00.csv"
            with self.assertRaises(IntakeError):
                admit_members(archive, ReadOptions(), "s")
        with ZipFile(path) as archive:
            info = archive.infolist()[0]
            info.external_attr = (stat.S_IFDIR | 0o700) << 16
            with self.assertRaises(IntakeError):
                admit_members(archive, ReadOptions(), "s")

    def test_archive_file_open_error_is_translated(self):
        path = self.root / "records.zip"
        with ZipFile(path, "w") as archive:
            archive.writestr("data.csv", "id\n1")
        with patch.object(Path, "open", side_effect=PermissionError("blocked")):
            with self.assertRaises(IntakeError):
                inspect_archive(path)
            with self.assertRaises(IntakeError):
                list(read_records(path))
