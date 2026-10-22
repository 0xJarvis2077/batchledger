"""Untrusted ZIP metadata cannot select paths or bypass expansion budgets."""

import io
import struct
import unittest
import warnings
import zipfile

from batchledger.delivery.options import BundleLimits
from batchledger.delivery.zip_safety import inspect_members, small_member
from batchledger.errors import IntegrityError


def archive_bytes(extra=None, *, compression=zipfile.ZIP_STORED):
    buffer = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        with zipfile.ZipFile(buffer, "w", compression=compression) as archive:
            for name in ("manifest.json", "provenance.json", "records.jsonl"):
                archive.writestr(name, b"x")
            if extra is not None:
                name, data = extra
                archive.writestr(name, data)
    return buffer.getvalue()


class ZipSafetyTests(unittest.TestCase):
    def test_required_allowlist_accepts_stored_and_deflated(self):
        for compression in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            with zipfile.ZipFile(
                io.BytesIO(archive_bytes(compression=compression))
            ) as archive:
                self.assertEqual(len(inspect_members(archive, BundleLimits())), 3)

    def test_path_traversal_absolute_and_backslash_names_rejected(self):
        for name in (
            "../escape",
            "/absolute",
            "a/records.jsonl",
            "a\\records.jsonl",
            "records.jsonl\x00x",
        ):
            data = archive_bytes((name, b"x"))
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                with self.subTest(name=name), self.assertRaises(IntegrityError):
                    inspect_members(archive, BundleLimits())

    def test_duplicate_names_rejected(self):
        with zipfile.ZipFile(
            io.BytesIO(archive_bytes(("records.jsonl", b"other")))
        ) as archive:
            with self.assertRaisesRegex(IntegrityError, "duplicate"):
                inspect_members(archive, BundleLimits())

    def test_symlink_and_device_modes_rejected(self):
        for mode in (0o120777, 0o020600, 0o040755):
            info = zipfile.ZipInfo("records.csv")
            info.create_system = 3
            info.external_attr = mode << 16
            with zipfile.ZipFile(
                io.BytesIO(archive_bytes((info, b"target")))
            ) as archive:
                with self.assertRaisesRegex(IntegrityError, "regular"):
                    inspect_members(archive, BundleLimits())

    def test_encryption_flag_rejected_before_decryption_attempt(self):
        data = bytearray(archive_bytes())
        offset = 0
        while True:
            offset = data.find(b"PK\x01\x02", offset)
            if offset < 0:
                break
            flags = struct.unpack_from("<H", data, offset + 8)[0]
            struct.pack_into("<H", data, offset + 8, flags | 1)
            offset += 4
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            with self.assertRaisesRegex(IntegrityError, "Encrypted"):
                inspect_members(archive, BundleLimits())

    def test_compression_bomb_ratio_rejected(self):
        payload = archive_bytes(
            ("records.csv", b"0" * 100000), compression=zipfile.ZIP_DEFLATED
        )
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            with self.assertRaisesRegex(IntegrityError, "ratio"):
                inspect_members(archive, BundleLimits(max_compression_ratio=5))

    def test_small_metadata_reader_is_bounded(self):
        payload = archive_bytes(("records.csv", b"abc"))
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            self.assertEqual(small_member(archive, "records.csv", 3), b"abc")
            with self.assertRaises(IntegrityError):
                small_member(archive, "records.csv", 2)
