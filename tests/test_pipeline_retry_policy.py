"""Retry progression is bounded and uses no wall-clock sleep."""

import unittest

from batchledger.errors import ValidationError
from batchledger.pipeline import RetryPolicy
from batchledger.pipeline.validation import json_object, timestamp


class RetryPolicyTests(unittest.TestCase):
    def test_exponential_backoff_caps(self):
        policy = RetryPolicy(base_delay=2, max_delay=5)
        self.assertEqual(
            [policy.delay(attempt) for attempt in (1, 2, 3, 50)], [2, 4, 5, 5]
        )

    def test_zero_delay_is_explicitly_supported(self):
        self.assertEqual(RetryPolicy(base_delay=0, max_delay=0).delay(2), 0)

    def test_invalid_attempts_and_delays_fail(self):
        for options in (
            {"max_attempts": True},
            {"max_attempts": 0},
            {"max_attempts": 101},
            {"base_delay": -1},
            {"max_delay": float("inf")},
            {"base_delay": 3, "max_delay": 2},
        ):
            with self.subTest(options=options), self.assertRaises(ValidationError):
                RetryPolicy(**options)
        for attempt in (0, -1, True, 101):
            with self.assertRaises(ValidationError):
                RetryPolicy().delay(attempt)

    def test_timestamp_contract(self):
        for value in (-1, True, "1", None, float("nan"), float("inf")):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                timestamp(value)
        self.assertEqual(timestamp(1), 1.0)

    def test_json_state_detects_cycles_and_invalid_unicode(self):
        recursive = {}
        recursive["self"] = recursive
        for value in (recursive, {"x": "\ud800"}, {"x": object()}):
            with self.assertRaises(ValidationError):
                json_object(value, "result")
