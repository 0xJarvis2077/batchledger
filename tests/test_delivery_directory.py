"""Directory budgets are enforced before Python allocates ZIP entry objects."""

import io
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

from batchledger.delivery import verify_bundle
from batchledger.delivery.zip_safety import preflight_directory
from batchledger.errors import IntegrityError


def archive_bytes(names=None, comment=b""):
    stream = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        with zipfile.ZipFile(stream, "w") as archive:
            for name in names or ["manifest.json", "provenance.json", "records.jsonl"]:
                archive.writestr(name, b"x")
            archive.comment = comment
    return stream.getvalue()


class DirectoryBudgetTests(unittest.TestCase):
    def test_valid_directory_with_comment_resets_stream(self):
        source = io.BytesIO(archive_bytes(comment=b"synthetic bundle"))
        preflight_directory(source)
        self.assertEqual(source.tell(), 0)

    def test_thousand_entries_are_rejected_before_zipfile_constructor(self):
        payload = archive_bytes(["records.jsonl"] * 1000)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "many.zip"
            path.write_bytes(payload)
            with patch("batchledger.delivery.verify.zipfile.ZipFile") as constructor:
                with self.assertRaisesRegex(IntegrityError, "member count"):
                    verify_bundle(path)
                constructor.assert_not_called()

    def test_forged_small_eocd_count_does_not_hide_actual_entries(self):
        payload = bytearray(archive_bytes(["records.jsonl"] * 1000))
        marker = payload.rindex(b"PK\x05\x06")
        struct.pack_into("<HH", payload, marker + 8, 3, 3)
        with self.assertRaisesRegex(IntegrityError, "duplicate"):
            preflight_directory(io.BytesIO(payload))

    def test_huge_directory_declaration_is_rejected_without_allocation(self):
        payload = bytearray(archive_bytes())
        marker = payload.rindex(b"PK\x05\x06")
        struct.pack_into("<I", payload, marker + 12, 2_000_000)
        with self.assertRaisesRegex(IntegrityError, "budget"):
            preflight_directory(io.BytesIO(payload))

    def test_missing_truncated_and_trailing_data_are_rejected(self):
        valid = archive_bytes()
        for payload in (b"not zip", valid[:-10], valid + b"trailing"):
            with self.subTest(size=len(payload)), self.assertRaises(IntegrityError):
                preflight_directory(io.BytesIO(payload))

    def test_multipart_and_zip64_end_records_are_rejected(self):
        for location, value, code in (
            (4, 1, "<H"),
            (10, 65535, "<H"),
            (12, 0xFFFFFFFF, "<I"),
        ):
            payload = bytearray(archive_bytes())
            marker = payload.rindex(b"PK\x05\x06")
            struct.pack_into(code, payload, marker + location, value)
            if location == 10:
                struct.pack_into("<H", payload, marker + 8, value)
            with self.subTest(location=location), self.assertRaises(IntegrityError):
                preflight_directory(io.BytesIO(payload))

    def test_directory_offset_and_member_variable_lengths_are_bounded(self):
        payload = bytearray(archive_bytes())
        marker = payload.rindex(b"PK\x05\x06")
        original = bytes(payload)
        struct.pack_into("<I", payload, marker + 16, 0)
        with self.assertRaisesRegex(IntegrityError, "bounds"):
            preflight_directory(io.BytesIO(payload))
        payload = bytearray(original)
        member = payload.index(b"PK\x01\x02")
        struct.pack_into("<H", payload, member + 30, 65535)
        with self.assertRaisesRegex(IntegrityError, "bounds"):
            preflight_directory(io.BytesIO(payload))

    def test_case_path_aliases_and_duplicate_names_fail_in_preflight(self):
        for name in ("Records.jsonl", "../records.jsonl", "records.jsonl", "extra"):
            payload = archive_bytes(
                ["manifest.json", "provenance.json", "records.jsonl", name]
            )
            with self.subTest(name=name), self.assertRaises(IntegrityError):
                preflight_directory(io.BytesIO(payload))
