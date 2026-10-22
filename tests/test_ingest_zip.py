"""Archive intake is ordered, bounded, read-only and closes on interruption."""

from contextlib import closing
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

from batchledger.ingest import IntakeError, IntakeLimitError, ReadOptions, read_records


class ZipReadingTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.path = self.root / "batch.zip"

    def write(self, entries, **kwargs):
        with ZipFile(self.path, "w", **kwargs) as archive:
            for name, payload in entries:
                archive.writestr(name, payload)

    def test_mixed_adapters_and_deterministic_member_order(self):
        entries = [
            ("z.jsonl", '{"id":3}\n'),
            ("a.csv", "id\n1\n"),
            ("m.json", '[{"id":2}]'),
        ]
        self.write(entries)
        expected = [{"id": "1"}, {"id": 2}, {"id": 3}]
        self.assertEqual(list(read_records(self.path)), expected)
        self.write(list(reversed(entries)))
        self.assertEqual(list(read_records(self.path)), expected)

    def test_member_selection_is_exact(self):
        self.write([("a.csv", "id\n1"), ("b.csv", "id\n2")])
        self.assertEqual(
            list(read_records(self.path, ReadOptions(archive_member="b.csv"))),
            [{"id": "2"}],
        )

    def test_archive_intake_does_not_extract_files(self):
        self.write([("nested/data.csv", "id\n1")])
        before = set(self.root.iterdir())
        self.assertEqual(list(read_records(self.path)), [{"id": "1"}])
        self.assertEqual(set(self.root.iterdir()), before)

    def test_row_budget_is_shared_across_members(self):
        self.write([("a.csv", "id\n1"), ("b.csv", "id\n2")])
        with self.assertRaises(IntakeLimitError):
            list(read_records(self.path, ReadOptions(max_rows=1)))

    def test_json_allocation_budget_applies_inside_archive(self):
        self.write([("data.json", '[{"id":1}]')])
        with self.assertRaises(IntakeLimitError):
            list(read_records(self.path, ReadOptions(max_json_bytes=5)))

    def test_bad_member_reports_archive_and_member_name(self):
        self.write([("nested/data.csv", "a,b\n1")])
        with self.assertRaises(IntakeError) as error:
            list(read_records(self.path))
        self.assertEqual(error.exception.source, "batch.zip!nested/data.csv")

    def test_deflated_records_can_be_read(self):
        self.write([("data.jsonl", '{"id":1}\n')], compression=ZIP_DEFLATED)
        self.assertEqual(list(read_records(self.path)), [{"id": 1}])

    def test_crc_corruption_is_domain_error(self):
        self.write([("data.csv", "id\nunique-value\n")])
        data = self.path.read_bytes().replace(b"unique-value", b"mutate-value")
        self.path.write_bytes(data)
        with self.assertRaises(IntakeError):
            list(read_records(self.path))

    def test_cancellation_releases_archive_and_member_handles(self):
        self.write([("data.jsonl", "{}\n{}\n")])
        captured = []
        real_open = ZipFile.open

        def capture(archive, *args, **kwargs):
            stream = real_open(archive, *args, **kwargs)
            captured.append(stream)
            return stream

        with patch.object(ZipFile, "open", capture):
            with closing(read_records(self.path)) as records:
                self.assertEqual(next(records), {})
                self.assertFalse(captured[0].closed)
        self.assertTrue(captured[0].closed)

    def test_full_read_verifies_even_the_last_member(self):
        self.write([("a.jsonl", "{}\n"), ("z.csv", "id\nunique-value\n")])
        self.path.write_bytes(
            self.path.read_bytes().replace(b"unique-value", b"mutate-value")
        )
        with closing(read_records(self.path)) as rows:
            self.assertEqual(next(rows), {})
            with self.assertRaises(IntakeError):
                list(rows)

    def test_unsafe_later_member_blocks_first_record(self):
        self.write([("a.csv", "id\n1"), ("../z.csv", "id\n2")])
        with closing(read_records(self.path)) as records:
            with self.assertRaises(IntakeError):
                next(records)
