"""Every ZIP entry is admitted before any selected data is exposed."""

from pathlib import Path
import stat
import struct
import tempfile
import unittest
import warnings
from zipfile import ZIP_BZIP2, ZIP_DEFLATED, ZipFile, ZipInfo

from batchledger.ingest import (
    IntakeError,
    IntakeLimitError,
    ReadOptions,
    inspect_archive,
)
from batchledger.ingest.archive import admit_members


class ArchiveAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "batch.zip"

    def write(self, entries, **kwargs):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with ZipFile(self.path, "w", **kwargs) as archive:
                for name, payload in entries:
                    archive.writestr(name, payload)

    def test_inspection_sorts_supported_members(self):
        self.write([("z.jsonl", "{}"), ("notes.txt", "read me"), ("a.csv", "id\n1\n")])
        members = inspect_archive(self.path)
        self.assertEqual([item.name for item in members], ["a.csv", "z.jsonl"])
        self.assertEqual([item.format for item in members], ["csv", "jsonl"])
        self.assertEqual(members[0].size_bytes, 5)

    def test_relative_nested_paths_are_allowed(self):
        self.write([("records/", ""), ("records/data.json", "[{}]")])
        self.assertEqual(inspect_archive(self.path)[0].name, "records/data.json")

    def test_traversal_and_platform_alias_paths_are_rejected(self):
        names = [
            "../data.csv",
            "/data.csv",
            "a/../data.csv",
            "./data.csv",
            "a//data.csv",
            "C:data.csv",
            "a\\data.csv",
            "a./data.csv",
            "a /data.csv",
            "a\x01.csv",
        ]
        for name in names:
            with self.subTest(name=name):
                self.write([(name, "id\n1")])
                with self.assertRaises(IntakeError):
                    inspect_archive(self.path)

    def test_exact_case_and_unicode_collisions_are_rejected(self):
        for names in (("a.csv", "a.csv"), ("A.csv", "a.csv"), ("é.csv", "e\u0301.csv")):
            with self.subTest(names=names):
                self.write([(name, "id\n1") for name in names])
                with self.assertRaisesRegex(IntakeError, "colliding"):
                    inspect_archive(self.path)

    def test_symlink_fifo_and_device_entries_are_rejected(self):
        for mode in (stat.S_IFLNK, stat.S_IFIFO, stat.S_IFCHR, stat.S_IFSOCK):
            info = ZipInfo("data.csv")
            info.create_system = 3
            info.external_attr = (mode | 0o600) << 16
            with self.subTest(mode=mode):
                self.write([(info, "id\n1")])
                with self.assertRaisesRegex(IntakeError, "special-file"):
                    inspect_archive(self.path)

    def test_selection_does_not_bypass_other_member_safety(self):
        self.write([("data.csv", "id\n1"), ("../notes.txt", "bad")])
        with self.assertRaises(IntakeError):
            inspect_archive(self.path, ReadOptions(archive_member="data.csv"))

    def test_missing_or_unsupported_selection_is_error(self):
        self.write([("data.csv", "id\n1"), ("notes.txt", "x")])
        for name in ("missing.csv", "notes.txt"):
            with self.subTest(name=name), self.assertRaises(IntakeError):
                inspect_archive(self.path, ReadOptions(archive_member=name))

    def test_archive_without_data_members_is_error(self):
        self.write([("notes.txt", "x")])
        with self.assertRaises(IntakeError):
            inspect_archive(self.path)

    def test_member_limit_applies_to_ignored_members(self):
        self.write([("data.csv", "id\n1"), ("notes.txt", "x")])
        with self.assertRaises(IntakeLimitError):
            inspect_archive(self.path, ReadOptions(max_archive_members=1))

    def test_expanded_total_counts_ignored_files(self):
        self.write([("data.csv", "id\n1"), ("notes.txt", "12345")])
        with self.assertRaises(IntakeLimitError):
            inspect_archive(self.path, ReadOptions(max_archive_bytes=8))

    def test_compression_ratio_is_checked_before_decompression(self):
        self.write([("data.csv", "id\n" + "x" * 10_000)], compression=ZIP_DEFLATED)
        with self.assertRaisesRegex(IntakeLimitError, "ratio"):
            inspect_archive(self.path, ReadOptions(max_compression_ratio=10))

    def test_unsupported_compression_is_rejected(self):
        self.write([("data.csv", "id\n1")], compression=ZIP_BZIP2)
        with self.assertRaisesRegex(IntakeError, "compression"):
            inspect_archive(self.path)

    def test_metadata_budget_is_checked_before_zipfile_allocation(self):
        self.write([("data.csv", "id\n1")])
        with self.assertRaisesRegex(IntakeLimitError, "metadata"):
            inspect_archive(self.path, ReadOptions(max_archive_metadata_bytes=1))

    def test_declared_encrypted_flag_is_rejected(self):
        self.write([("data.csv", "id\n1")])
        data = bytearray(self.path.read_bytes())
        for signature, flag_offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
            offset = data.index(signature) + flag_offset
            struct.pack_into("<H", data, offset, 1)
        self.path.write_bytes(data)
        with self.assertRaisesRegex(IntakeError, "encrypted"):
            inspect_archive(self.path)

    def test_multivolume_and_zip64_declarations_are_rejected(self):
        for offset, value in ((4, 1), (10, 65535)):
            self.write([("data.csv", "id\n1")])
            data = bytearray(self.path.read_bytes())
            start = data.rindex(b"PK\x05\x06")
            struct.pack_into("<H", data, start + offset, value)
            if offset == 10:
                struct.pack_into("<H", data, start + 8, value)
            self.path.write_bytes(data)
            with self.subTest(offset=offset), self.assertRaises(IntakeError):
                inspect_archive(self.path)

    def test_truncated_or_appended_garbage_is_rejected(self):
        self.write([("data.csv", "id\n1")])
        original = self.path.read_bytes()
        for content in (b"not zip", original[:-5], original + b"garbage"):
            with self.subTest(length=len(content)):
                self.path.write_bytes(content)
                with self.assertRaises(IntakeError):
                    inspect_archive(self.path)

    def test_archive_comment_is_supported(self):
        self.write([("data.csv", "id\n1")])
        with ZipFile(self.path, "a") as archive:
            archive.comment = b"synthetic fixture"
        self.assertEqual(len(inspect_archive(self.path)), 1)

    def test_directory_payload_is_rejected(self):
        self.write([("folder/", "data"), ("data.csv", "id\n1")])
        with self.assertRaises(IntakeError):
            inspect_archive(self.path)

    def test_actual_directory_count_is_rechecked(self):
        self.write([("a.csv", "id\n1"), ("b.csv", "id\n2")])
        with ZipFile(self.path) as archive:
            with self.assertRaises(IntakeLimitError):
                admit_members(archive, ReadOptions(max_archive_members=1), "s")
