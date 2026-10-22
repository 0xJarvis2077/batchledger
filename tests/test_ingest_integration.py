"""Complete synthetic intake flows preserve input bytes and usable type evidence."""

from contextlib import closing
import csv
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZIP_DEFLATED, ZipFile

from batchledger.codec import canonical_json
from batchledger.ingest import (
    IntakeError,
    IntakeLimitError,
    ProfileOptions,
    ReadOptions,
    fingerprint,
    infer_schema,
    inspect_archive,
    inspect_source,
    profile_records,
    read_records,
)


class IntakeIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)

    def test_csv_identity_records_profile_and_schema_share_one_source(self):
        path = self.root / "records.csv"
        original = 'code,note\r\n001,"two\r\nlines"\r\n002,plain\r\n'.encode("utf8")
        path.write_bytes(original)
        identity = inspect_source(path)
        with closing(read_records(path)) as rows:
            report = profile_records(rows)
        with closing(read_records(path)) as rows:
            schema = infer_schema(rows)
        self.assertEqual(report.rows, 2)
        self.assertEqual(identity.sha256, fingerprint(path))
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(schema.fields[0].name, "code")
        self.assertEqual(schema.fields[0].types, ("string",))

    def test_jsonl_serialization_roundtrip_is_canonical(self):
        path = self.root / "records.jsonl"
        records = [
            {"z": [1, {"a": None}], "label": "甲"},
            {"label": "β", "active": False, "count": 12},
        ]
        path.write_text(
            "\n".join(canonical_json(row) for row in records), encoding="utf8"
        )
        self.assertEqual(list(read_records(path)), records)
        self.assertEqual(
            canonical_json(list(read_records(path))), canonical_json(records)
        )

    def test_archive_profile_retains_member_type_differences(self):
        path = self.root / "mixed.zip"
        with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
            archive.writestr("a.csv", "id\n001\n")
            archive.writestr("b.jsonl", '{"id":2}\n')
        members = inspect_archive(path)
        profile = profile_records(read_records(path))
        self.assertEqual(len(members), 2)
        self.assertEqual(dict(profile.columns[0].types), {"integer": 1, "string": 1})
        self.assertEqual(
            infer_schema(read_records(path)).fields[0].types, ("integer", "string")
        )

    def test_profile_failure_can_release_file_with_explicit_ownership(self):
        path = self.root / "records.jsonl"
        path.write_text("{}\n{}\n", encoding="utf8")
        with closing(read_records(path)) as rows:
            with self.assertRaises(IntakeLimitError):
                profile_records(rows, ProfileOptions(max_rows=1))
        self.assertEqual(list(rows), [])

    def test_csv_writer_interoperates_with_unicode_quotes_and_empty_values(self):
        path = self.root / "records.csv"
        records = [
            {"id": "001", "value": 'a, "quote"'},
            {"id": "002", "value": "甲\n乙"},
            {"id": "003", "value": ""},
        ]
        with path.open("w", encoding="utf8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=["id", "value"])
            writer.writeheader()
            writer.writerows(records)
        self.assertEqual(list(read_records(path)), records)

    def test_tab_separated_source_requires_explicit_contract(self):
        path = self.root / "records.tsv"
        path.write_text("id\tname\n001\tA\n", encoding="utf8")
        with self.assertRaises(IntakeError):
            list(read_records(path))
        options = ReadOptions(format="csv", delimiter="\t")
        self.assertEqual(
            list(read_records(path, options)), [{"id": "001", "name": "A"}]
        )

    def test_alternate_encoding_does_not_mutate_original_file(self):
        path = self.root / "records.csv"
        original = "id,name\n001,café\n".encode("latin1")
        path.write_bytes(original)
        self.assertEqual(
            list(read_records(path, ReadOptions(encoding="latin1"))),
            [{"id": "001", "name": "café"}],
        )
        self.assertEqual(path.read_bytes(), original)

    def test_strict_decoding_rejects_replacement_character_workarounds(self):
        path = self.root / "records.jsonl"
        path.write_bytes(b'{"a":"\xff"}\n')
        with self.assertRaises(IntakeError):
            list(read_records(path))

    def test_json_escaped_surrogate_pairs_are_valid_unicode(self):
        path = self.root / "records.json"
        path.write_text('[{"name":"\\ud83d\\ude00"}]', encoding="utf8")
        self.assertEqual(list(read_records(path)), [{"name": "😀"}])

    def test_unpaired_surrogate_values_and_keys_are_domain_errors(self):
        path = self.root / "records.jsonl"
        for content in ('{"a":"\\ud800"}', '{"\\udfff":1}'):
            path.write_text(content, encoding="utf8")
            with self.subTest(content=content), self.assertRaises(IntakeError):
                list(read_records(path))

    def test_bom_before_quoted_header_with_explicit_utf8(self):
        path = self.root / "records.csv"
        path.write_text('\ufeff"id",name\n001,A\n', encoding="utf8")
        self.assertEqual(
            list(read_records(path, ReadOptions(encoding="utf8"))),
            [{"id": "001", "name": "A"}],
        )

    def test_archive_selection_cannot_be_silently_ignored(self):
        path = self.root / "records.csv"
        path.write_text("id\n1", encoding="utf8")
        with self.assertRaisesRegex(IntakeError, "only valid"):
            list(read_records(path, ReadOptions(archive_member="data.csv")))

    def test_nontext_codecs_fail_before_opening_input(self):
        for encoding in ("base64_codec", "hex_codec", "zlib_codec"):
            with self.subTest(encoding=encoding), self.assertRaises(IntakeError):
                ReadOptions(encoding=encoding)

    def test_concurrent_iterators_have_independent_limits(self):
        first = self.root / "first.csv"
        second = self.root / "second.csv"
        first.write_text("a\n1\n2", encoding="utf8")
        second.write_text("a\n123\n456", encoding="utf8")
        with closing(read_records(first, ReadOptions(max_field_chars=1))) as left:
            with closing(read_records(second, ReadOptions(max_field_chars=3))) as right:
                self.assertEqual(next(left), {"a": "1"})
                self.assertEqual(next(right), {"a": "123"})
                self.assertEqual(next(left), {"a": "2"})
                self.assertEqual(next(right), {"a": "456"})

    def test_caller_records_remain_unchanged_after_profile(self):
        records = [{"a": {"b": [1, 2]}}, {"a": None}]
        before = json.dumps(records, sort_keys=True)
        profile_records(records)
        infer_schema(records)
        self.assertEqual(json.dumps(records, sort_keys=True), before)

    def test_large_generated_jsonl_profile_has_bounded_distinct_state(self):
        path = self.root / "generated.jsonl"
        with path.open("w", encoding="utf8") as stream:
            for value in range(5_000):
                stream.write(json.dumps({"id": value, "group": value % 5}) + "\n")
        profile = profile_records(
            read_records(path), ProfileOptions(max_distinct_per_column=10)
        )
        columns = {column.name: column for column in profile.columns}
        self.assertEqual(profile.rows, 5_000)
        self.assertEqual(columns["group"].distinct_count, 5)
        self.assertIsNone(columns["id"].distinct_count)
        self.assertEqual(columns["id"].distinct_lower_bound, 11)

    def test_reading_requires_no_sidecar_files(self):
        path = self.root / "records.json"
        path.write_text('[{"id":1}]', encoding="utf8")
        before = sorted(item.name for item in self.root.iterdir())
        inspect_source(path)
        infer_schema(read_records(path))
        self.assertEqual(sorted(item.name for item in self.root.iterdir()), before)
