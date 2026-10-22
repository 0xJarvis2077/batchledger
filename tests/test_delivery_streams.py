"""Byte-oriented interchange rejects malformed, ambiguous and overlong records."""

import io
from pathlib import Path
import tempfile
import unittest

from batchledger.delivery.options import BundleLimits
from batchledger.delivery.streams import read_jsonl, write_chunks, file_summary
from batchledger.errors import IntegrityError, ValidationError


class DeliveryStreamTests(unittest.TestCase):
    def test_canonical_jsonl_roundtrip(self):
        self.assertEqual(
            list(read_jsonl(io.BytesIO(b'{"a":1}\n{}\n'), BundleLimits())),
            [{"a": 1}, {}],
        )

    def test_invalid_record_shapes_and_encodings_rejected(self):
        for data in (
            b"{}",
            b"{}\r\n",
            b"\n",
            b"[]\n",
            b'{"a":1,"a":2}\n',
            b'{"a":NaN}\n',
            b'{ "a": 1 }\n',
            b'"x"\n',
            b"\xff\n",
        ):
            with self.subTest(data=data), self.assertRaises(IntegrityError):
                list(read_jsonl(io.BytesIO(data), BundleLimits()))

    def test_row_and_record_limits(self):
        with self.assertRaises(IntegrityError):
            list(read_jsonl(io.BytesIO(b"{}\n{}\n"), BundleLimits(max_rows=1)))
        with self.assertRaises(IntegrityError):
            list(
                read_jsonl(
                    io.BytesIO(b'{"value":"long"}\n'), BundleLimits(max_record_bytes=4)
                )
            )
        self.assertEqual(
            list(read_jsonl(io.BytesIO(b"{}\n"), BundleLimits(max_record_bytes=2))),
            [{}],
        )

    def test_byte_writes_hash_actual_content_and_close_source_on_limit(self):
        closed = []

        def chunks():
            try:
                yield b"abc"
                yield b"def"
            finally:
                closed.append(True)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bytes"
            with self.assertRaises(ValidationError):
                write_chunks(path, chunks(), 4)
            self.assertEqual(closed, [True])
            self.assertEqual(path.read_bytes(), b"abc")

    def test_file_summary_and_archive_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bytes"
            summary = write_chunks(path, [b"ab", b"cd"], 4)
            self.assertEqual(file_summary(path), summary)
            with self.assertRaises(ValidationError):
                file_summary(path, 3)
