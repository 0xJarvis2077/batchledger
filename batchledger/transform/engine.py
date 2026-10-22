"""Bounded deterministic execution with all-or-error materialized results."""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from batchledger.codec import canonical_json
from batchledger.errors import ValidationError
from batchledger.transform import conversion, projection, textops
from batchledger.transform.plan import TransformPlan
from batchledger.transform.rows import copy_record


@dataclass(frozen=True)
class TransformResult:
    """Records and metadata; no input object is reused in the result."""

    records: list[dict[str, Any]]
    lineage: dict[str, Any]


def iter_transformed(records: Iterable[dict], plan: TransformPlan) -> Iterator[dict]:
    """Stream row-local operations, validating input and output resource bounds."""
    used = 0
    operations = plan.operations
    for index, raw in enumerate(records, 1):
        if index > plan.max_rows:
            raise ValidationError(f"Input exceeds max_rows={plan.max_rows}")
        record = copy_record(raw)
        used += len(canonical_json(record).encode("utf-8"))
        if used > plan.max_bytes:
            raise ValidationError(f"Input exceeds max_bytes={plan.max_bytes}")
        try:
            for operation in operations:
                if operation["op"] == "cast":
                    record = conversion.apply(record, operation)
                elif operation["op"] == "text":
                    record = textops.apply(record, operation)
                else:
                    record = projection.apply(record, operation)
        except ValidationError as exc:
            raise ValidationError(f"Row {index}: {exc}") from exc
        if len(canonical_json(record).encode("utf-8")) > plan.max_bytes:
            raise ValidationError(f"Output row {index} exceeds max_bytes")
        yield record


def transform_records(records: Iterable[dict], plan: TransformPlan) -> TransformResult:
    """Materialize a successful result; errors never return a partial result."""
    output = []
    used = 0
    for record in iter_transformed(records, plan):
        used += len(canonical_json(record).encode("utf-8"))
        if used > plan.max_bytes:
            raise ValidationError(f"Output exceeds max_bytes={plan.max_bytes}")
        output.append(record)
    return TransformResult(output, {"plan_digest": plan.fingerprint, "output_count": len(output)})
