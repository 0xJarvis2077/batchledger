"""Runnable baseline and canonical identity contracts."""

import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from batchledger.codec import canonical_json, digest, parse_json
from batchledger.errors import ValidationError
from tools.build import build


class BaselineTests(unittest.TestCase):
    def test_json_order_has_stable_digest(self):
        self.assertEqual(digest({"b": 2, "a": 1}), digest({"a": 1, "b": 2}))

    def test_unicode_roundtrip(self):
        value = {"name": "合成记录", "items": [None, True, 1.5]}
        self.assertEqual(parse_json(canonical_json(value)), value)

    def test_invalid_json_rejected(self):
        for text in ('{"a":1,"a":2}', "NaN", "{", "Infinity"):
            with self.subTest(text=text), self.assertRaises(ValidationError):
                parse_json(text)

    def test_non_finite_and_objects_rejected(self):
        for value in (math.nan, math.inf, object()):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                canonical_json(value)

    def test_zipapp_is_reproducible_and_runnable(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as folder:
            first = build(root, Path(folder) / "first.pyz")
            second = build(root, Path(folder) / "second.pyz")
            self.assertEqual(first.read_bytes(), second.read_bytes())
            result = subprocess.run(
                [sys.executable, str(first), "--version"],
                capture_output=True,
                text=True,
                check=True,
                cwd=folder,
            )
            self.assertEqual(result.stdout.strip(), "0.1.0")
