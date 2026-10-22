"""Resource policies reject ambiguous or ineffective limits at construction."""

from dataclasses import FrozenInstanceError
import unittest

from batchledger.errors import ValidationError
from batchledger.ingest import IntakeError, ReadOptions


class OptionsTests(unittest.TestCase):
    def test_default_policy_is_strict_and_finite(self):
        options = ReadOptions()
        self.assertFalse(options.skip_blank_lines)
        self.assertEqual(options.encoding, "utf-8-sig")
        self.assertGreater(options.max_rows, 0)

    def test_every_limit_rejects_invalid_values(self):
        for name in ReadOptions.__dataclass_fields__:
            if name.startswith("max_"):
                for value in (0, -1, True, 1.2, "100", None):
                    with self.subTest(name=name, value=value):
                        with self.assertRaises(ValidationError):
                            ReadOptions(**{name: value})

    def test_invalid_formats_and_encodings(self):
        for options in (
            {"format": "yaml"},
            {"format": "CSV"},
            {"encoding": "unknown-codec"},
            {"encoding": ""},
            {"encoding": None},
        ):
            with self.subTest(options=options), self.assertRaises(IntakeError):
                ReadOptions(**options)

    def test_invalid_delimiters(self):
        for value in ("", "ab", "\n", "\r", "\x00", '"', None):
            with self.subTest(value=value), self.assertRaises(IntakeError):
                ReadOptions(delimiter=value)

    def test_strict_types_for_optional_controls(self):
        for options in (
            {"skip_blank_lines": 1},
            {"archive_member": ""},
            {"archive_member": 1},
        ):
            with self.subTest(options=options), self.assertRaises(IntakeError):
                ReadOptions(**options)

    def test_options_are_immutable(self):
        with self.assertRaises(FrozenInstanceError):
            ReadOptions().max_rows = 20

    def test_error_location_preserves_structured_fields(self):
        error = IntakeError("invalid width", source="batch.csv", line=4)
        self.assertEqual(str(error), "batch.csv:4: invalid width")
        self.assertEqual(error.line, 4)
        self.assertEqual(error.source, "batch.csv")
