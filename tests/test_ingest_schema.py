"""Inference documents observed types and never guesses away identifier fidelity."""

from itertools import islice
import unittest

from batchledger.ingest import infer_schema, profile_records, schema_from_profile


class SchemaTests(unittest.TestCase):
    def test_numeric_looking_text_stays_string(self):
        schema = infer_schema([{"code": "001"}, {"code": "002"}])
        self.assertEqual(schema.fields[0].types, ("string",))

    def test_integer_and_float_generalize_to_number(self):
        schema = infer_schema([{"value": 1}, {"value": 1.25}])
        self.assertEqual(schema.fields[0].types, ("number",))

    def test_integer_only_remains_integer(self):
        self.assertEqual(infer_schema([{"a": 1}]).fields[0].types, ("integer",))

    def test_booleans_do_not_generalize_to_number(self):
        schema = infer_schema([{"a": True}, {"a": 1}])
        self.assertEqual(schema.fields[0].types, ("boolean", "integer"))

    def test_missing_does_not_imply_nullable(self):
        field = infer_schema([{"a": 1}, {}]).fields[0]
        self.assertFalse(field.required)
        self.assertFalse(field.nullable)

    def test_nullable_does_not_imply_optional(self):
        field = infer_schema([{"a": 1}, {"a": None}]).fields[0]
        self.assertTrue(field.required)
        self.assertTrue(field.nullable)

    def test_null_only_field_does_not_invent_a_type(self):
        field = infer_schema([{"a": None}]).fields[0]
        self.assertEqual(field.types, ())
        self.assertTrue(field.nullable)

    def test_heterogeneous_shapes_are_not_silently_flattened(self):
        schema = infer_schema([{"a": []}, {"a": {}}])
        self.assertEqual(schema.fields[0].types, ("array", "object"))

    def test_empty_stream_has_empty_schema(self):
        self.assertEqual(infer_schema([]).to_dict(), {"rows_observed": 0, "fields": []})

    def test_existing_profile_can_supply_schema_without_reread(self):
        records = [{"a": 1}, {"a": 2, "b": "x"}]
        self.assertEqual(
            schema_from_profile(profile_records(records)), infer_schema(records)
        )

    def test_sampling_is_explicit_and_observation_count_is_visible(self):
        records = iter([{"a": 1}, {"a": 2}, {"a": "later"}])
        schema = infer_schema(islice(records, 2))
        self.assertEqual(schema.rows_observed, 2)
        self.assertEqual(schema.fields[0].types, ("integer",))
        self.assertEqual(next(records), {"a": "later"})

    def test_export_is_deterministic_and_plain_json_shape(self):
        schema = infer_schema([{"z": False, "a": "text"}]).to_dict()
        self.assertEqual(
            schema,
            {
                "rows_observed": 1,
                "fields": [
                    {
                        "name": "a",
                        "types": ["string"],
                        "required": True,
                        "nullable": False,
                    },
                    {
                        "name": "z",
                        "types": ["boolean"],
                        "required": True,
                        "nullable": False,
                    },
                ],
            },
        )
