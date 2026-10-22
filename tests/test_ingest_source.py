"""Metadata inspection is deterministic and bounded before parsing begins."""

import hashlib
from pathlib import Path
import tempfile
import unittest

from batchledger.ingest import IntakeError, IntakeLimitError, ReadOptions
from batchledger.ingest import fingerprint, inspect_source
from batchledger.ingest.source import detect_format


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)

    def test_identity_uses_original_bytes(self):
        path = self.root / "sample.csv"
        payload = b"a,b\r\n1,2\r\n"
        path.write_bytes(payload)
        info = inspect_source(path)
        self.assertEqual(info.name, "sample.csv")
        self.assertEqual(info.format, "csv")
        self.assertEqual(info.size_bytes, len(payload))
        self.assertEqual(info.sha256, hashlib.sha256(payload).hexdigest())

    def test_digest_is_path_independent(self):
        first = self.root / "first.csv"
        second = self.root / "second.jsonl"
        first.write_bytes(b"same bytes")
        second.write_bytes(b"same bytes")
        self.assertEqual(fingerprint(first), fingerprint(second))

    def test_empty_file_has_standard_digest(self):
        path = self.root / "empty.jsonl"
        path.touch()
        self.assertEqual(fingerprint(path), hashlib.sha256(b"").hexdigest())

    def test_unsupported_format_requires_explicit_override(self):
        path = self.root / "records.data"
        path.write_text("{}", encoding="utf8")
        with self.assertRaises(IntakeError):
            inspect_source(path)
        self.assertEqual(
            inspect_source(path, ReadOptions(format="json")).format, "json"
        )

    def test_suffix_aliases_and_case(self):
        self.assertEqual(detect_format(Path("DATA.CSV")), "csv")
        self.assertEqual(detect_format(Path("batch.ndjson")), "jsonl")

    def test_missing_source_is_domain_error(self):
        with self.assertRaises(IntakeError):
            fingerprint(self.root / "missing.csv")

    def test_directory_is_not_a_data_source(self):
        with self.assertRaises(IntakeError):
            fingerprint(self.root)

    def test_limit_rejects_large_sources(self):
        path = self.root / "data.csv"
        path.write_bytes(b"1234")
        with self.assertRaises(IntakeLimitError):
            fingerprint(path, ReadOptions(max_file_bytes=3))
        self.assertEqual(
            fingerprint(path, ReadOptions(max_file_bytes=4)),
            hashlib.sha256(b"1234").hexdigest(),
        )
