"""Replay validates immutable snapshots and all explicit evidence relationships."""

from pathlib import Path
import tempfile
import unittest

from batchledger.errors import IntegrityError
from batchledger.services.transform import replay_transform, run_transform
from batchledger.storage.catalog import Catalog
from batchledger.storage.workspace import Workspace
from batchledger.transform import TransformPlan


class ReplayIntegrityTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        Workspace.initialize(root)
        self.catalog = Catalog(root)
        self.addCleanup(self.catalog.close)
        self.source = self.catalog.put("source", [{"x": "1"}])
        self.plan = TransformPlan.from_dict(
            {"operations": [{"op": "cast", "field": "x", "to": "integer"}]}
        )
        self.published = run_transform(
            self.catalog, self.source.id, "output", self.plan
        )
        self.output = self.catalog.resolve(self.published["dataset_id"])
        self.evidence = self.catalog.resolve(self.published["lineage_id"])

    def clone_output(self, metadata=None, evidence=None):
        details = dict(self.output.metadata)
        if metadata is not None:
            details.update(metadata)
        if evidence is not None:
            details["lineage_id"] = evidence.id
        return self.catalog.put(
            "clone", self.catalog.records(self.output.id), details, self.source.id
        )

    def test_every_snapshot_header_is_checked(self):
        identifiers = [
            self.source.id,
            self.output.id,
            self.published["plan_id"],
            self.evidence.id,
        ]
        for identifier in identifiers:
            with self.subTest(identifier=identifier):
                self.catalog.database.connection.execute(
                    "UPDATE datasets SET row_count=row_count+1 WHERE id=?",
                    (identifier,),
                )
                try:
                    with self.assertRaises(IntegrityError):
                        replay_transform(self.catalog, self.output.id)
                finally:
                    self.catalog.database.connection.execute(
                        "UPDATE datasets SET row_count=row_count-1 WHERE id=?",
                        (identifier,),
                    )

    def test_output_hash_and_row_digest_corruption_are_checked(self):
        self.catalog.database.connection.execute(
            "UPDATE datasets SET content_hash=? WHERE id=?", ("0" * 64, self.output.id)
        )
        with self.assertRaises(IntegrityError):
            replay_transform(self.catalog, self.output.id)
        self.catalog.database.connection.execute(
            "UPDATE datasets SET content_hash=? WHERE id=?",
            (self.output.content_hash, self.output.id),
        )
        self.catalog.database.connection.execute(
            "UPDATE records SET digest=? WHERE dataset_id=?", ("0" * 64, self.source.id)
        )
        with self.assertRaises(IntegrityError):
            replay_transform(self.catalog, self.output.id)

    def test_invalid_missing_and_alias_evidence_references_are_rejected(self):
        for value in (None, "alias", "0" * 64):
            with self.subTest(value=value):
                output = self.clone_output({"plan_id": value})
                with self.assertRaisesRegex(IntegrityError, "reference"):
                    replay_transform(self.catalog, output.id)

    def test_plan_digest_is_cross_checked_even_for_valid_snapshot(self):
        output = self.clone_output({"plan_digest": "0" * 64})
        with self.assertRaisesRegex(IntegrityError, "plan digest"):
            replay_transform(self.catalog, output.id)

    def test_lineage_parent_kind_and_plan_reference_are_cross_checked(self):
        other = self.catalog.put("other", [{"x": "1"}])
        cases = [
            (self.evidence.metadata, other.id),
            (
                {"kind": "ordinary", "plan_id": self.published["plan_id"]},
                self.source.id,
            ),
            ({"kind": "transform_lineage", "plan_id": other.id}, self.source.id),
        ]
        for metadata, parent in cases:
            with self.subTest(metadata=metadata, parent=parent):
                evidence = self.catalog.put(
                    "evidence-clone",
                    self.catalog.records(self.evidence.id),
                    metadata,
                    parent,
                )
                output = self.clone_output(evidence=evidence)
                with self.assertRaisesRegex(IntegrityError, "ancestry"):
                    replay_transform(self.catalog, output.id)

    def test_plan_snapshot_kind_and_parent_are_cross_checked(self):
        for metadata, parent in (
            ({"kind": "ordinary"}, None),
            ({"kind": "transform_plan"}, self.source.id),
        ):
            with self.subTest(metadata=metadata, parent=parent):
                plan = self.catalog.put(
                    "plan-clone", [self.plan.to_dict()], metadata, parent
                )
                output = self.clone_output({"plan_id": plan.id})
                with self.assertRaisesRegex(IntegrityError, "ancestry"):
                    replay_transform(self.catalog, output.id)

    def test_duplicate_summary_and_unknown_fields_are_not_ignored(self):
        entries = list(self.catalog.records(self.evidence.id))
        for modified in (
            [entries[0]] + entries,
            [dict(entries[0], ignored=True)] + entries[1:],
        ):
            with self.subTest(modified=modified):
                evidence = self.catalog.put(
                    "bad-envelope", modified, self.evidence.metadata, self.source.id
                )
                output = self.clone_output(evidence=evidence)
                with self.assertRaises(IntegrityError):
                    replay_transform(self.catalog, output.id)

    def test_corrupt_source_header_prevents_any_new_publication(self):
        before = self.catalog.summary()["datasets"]
        self.catalog.database.connection.execute(
            "UPDATE datasets SET row_count=999 WHERE id=?", (self.source.id,)
        )
        with self.assertRaises(IntegrityError):
            run_transform(self.catalog, self.source.id, "second", self.plan)
        self.assertEqual(self.catalog.summary()["datasets"], before)

    def test_verified_replay_preserves_deterministic_identity(self):
        self.assertEqual(
            replay_transform(self.catalog, self.output.id),
            {"dataset_id": self.output.id, "replayed": True, "row_count": 1},
        )
        self.assertEqual(
            run_transform(self.catalog, self.source.id, "output", self.plan),
            self.published,
        )
