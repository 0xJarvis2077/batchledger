"""Binary and physical-line budgets remain enforced during streaming."""

import io
import unittest

from batchledger.ingest import IntakeError, IntakeLimitError
from batchledger.ingest.streams import LimitedReader, bounded_lines, text_stream


class StreamTests(unittest.TestCase):
    def test_inclusive_binary_limit_and_ownership(self):
        raw = io.BytesIO(b"abc")
        with LimitedReader(raw, 3, "sample") as limited:
            self.assertEqual(limited.read(), b"abc")
            self.assertEqual(limited.read(), b"")
        self.assertTrue(raw.closed)

    def test_binary_overflow_does_not_silently_truncate(self):
        raw = io.BytesIO(b"abcd")
        with LimitedReader(raw, 3, "sample") as limited:
            with self.assertRaises(IntakeLimitError):
                limited.read()
        self.assertTrue(raw.closed)

    def test_readinto_reports_actual_count(self):
        with LimitedReader(io.BytesIO(b"ab"), 10, "sample") as limited:
            target = bytearray(8)
            self.assertEqual(limited.readinto(target), 2)
            self.assertEqual(target[:2], b"ab")

    def test_text_context_closes_on_consumer_failure(self):
        raw = io.BytesIO(b"name\nvalue\n")
        with self.assertRaises(RuntimeError):
            with text_stream(raw, limit=30, encoding="utf8", source="s") as text:
                self.assertEqual(text.readline(), "name\n")
                raise RuntimeError("consumer stopped")
        self.assertTrue(raw.closed)

    def test_bad_encoding_is_domain_error(self):
        raw = io.BytesIO(b"\xff")
        with self.assertRaises(IntakeError):
            with text_stream(raw, limit=10, encoding="utf8", source="s") as text:
                text.read()
        self.assertTrue(raw.closed)

    def test_line_limit_counts_unicode_characters(self):
        text = io.StringIO("甲乙\n丙\n")
        self.assertEqual(list(bounded_lines(text, 3, "s")), ["甲乙\n", "丙\n"])

    def test_line_limit_is_inclusive(self):
        self.assertEqual(list(bounded_lines(io.StringIO("abc"), 3, "s")), ["abc"])
        with self.assertRaises(IntakeLimitError):
            list(bounded_lines(io.StringIO("abcd"), 3, "s"))

    def test_nul_is_rejected_with_line(self):
        with self.assertRaises(IntakeError) as caught:
            list(bounded_lines(io.StringIO("ok\nbad\x00\n"), 20, "s"))
        self.assertEqual(caught.exception.line, 2)

    def test_empty_stream_is_empty(self):
        self.assertEqual(list(bounded_lines(io.StringIO(""), 1, "s")), [])
