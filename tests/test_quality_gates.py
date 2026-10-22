"""Dataset gates remain separate from quarantine decisions."""

import unittest

from batchledger.quality import QualitySpec
from batchledger.quality.gates import dataset_issues


class DatasetGateTests(unittest.TestCase):
    def test_empty_dataset_permitted_by_default(self):
        self.assertEqual(dataset_issues(0, 0, QualitySpec.from_dict({})), [])

    def test_minimum_count(self):
        spec = QualitySpec.from_dict({"min_rows": 2})
        self.assertEqual(dataset_issues(1, 0, spec)[0].code, "min_rows")
        self.assertEqual(dataset_issues(2, 0, spec), [])

    def test_maximum_count(self):
        spec = QualitySpec.from_dict({"max_rows": 2})
        self.assertEqual(dataset_issues(3, 0, spec)[0].code, "max_rows")
        self.assertEqual(dataset_issues(2, 0, spec), [])

    def test_error_budget_defaults_to_zero(self):
        issues = dataset_issues(1, 1, QualitySpec.from_dict({}))
        self.assertEqual(issues[0].code, "error_budget")
        self.assertIsNone(issues[0].row)

    def test_explicit_error_budget_is_inclusive(self):
        spec = QualitySpec.from_dict({"max_errors": 2})
        self.assertEqual(dataset_issues(3, 2, spec), [])
        self.assertEqual(dataset_issues(3, 3, spec)[0].code, "error_budget")

    def test_count_and_error_budget_report_independently(self):
        spec = QualitySpec.from_dict({"min_rows": 3})
        self.assertEqual(
            [issue.code for issue in dataset_issues(1, 1, spec)],
            ["min_rows", "error_budget"],
        )
