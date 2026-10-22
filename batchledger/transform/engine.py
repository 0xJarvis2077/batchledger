"""Bounded deterministic execution with all-or-error materialized results."""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from batchledger.codec import canonical_json
from batchledger.errors import ValidationError
from batchledger.transform.operations import GLOBAL_NAMES, apply, apply_batch
from batchledger.transform.plan import TransformPlan
from batchledger.transform.rows import Row, copy_record


@dataclass(frozen=True)
class TransformResult:
    """Records and metadata; no input object is reused in the result."""

    records: list[dict[str, Any]]
    lineage: dict[str, Any]


def checked_rows(records: Iterable[dict], plan: TransformPlan) -> Iterator[Row]:
    """Validate each input once and assign stable one-based provenance."""
    used = 0
    max_rows, max_bytes = plan.max_rows, plan.max_bytes
    for index, raw in enumerate(records, 1):
        if index > max_rows:
            raise ValidationError(f"Input exceeds max_rows={max_rows}")
        record = copy_record(raw)
        used += len(canonical_json(record).encode("utf-8"))
        if used > max_bytes:
            raise ValidationError(f"Input exceeds max_bytes={max_bytes}")
        yield Row(record, (index,))


def check_output(rows: Iterable[Row], plan: TransformPlan) -> list[Row]:
    """Bound every materialized intermediate, not only the final projection."""
    output = []
    used = 0
    max_rows, max_bytes = plan.max_rows, plan.max_bytes
    for row in rows:
        used += len(canonical_json(row.data).encode("utf-8"))
        if used > max_bytes:
            raise ValidationError(f"Output exceeds max_bytes={max_bytes}")
        output.append(row)
        if len(output) > max_rows:
            raise ValidationError(f"Output exceeds max_rows={max_rows}")
    return output


def row_step(rows: Iterable[Row], operation: dict[str, Any]) -> Iterator[Row]:
    """Wrap row-local failures with stable source location."""
    for row in rows:
        try:
            data = apply(row.data, operation)
        except ValidationError as exc:
            source = row.sources[0] if row.sources else "aggregate"
            raise ValidationError(f"Row {source}: {exc}") from exc
        if data is not None:
            yield row.with_data(data)


def iter_transformed(records: Iterable[dict], plan: TransformPlan) -> Iterator[dict]:
    """Stream row-local plans; global operations require transform_records."""
    operations = plan.operations
    if any(operation["op"] in GLOBAL_NAMES for operation in operations):
        raise ValidationError("Global operations require transform_records")
    used = 0
    max_bytes = plan.max_bytes
    for row in checked_rows(records, plan):
        current = row
        for operation in operations:
            result = list(row_step([current], operation))
            if not result:
                current = None
                break
            current = result[0]
            if len(canonical_json(current.data).encode("utf-8")) > max_bytes:
                raise ValidationError("Output row exceeds max_bytes")
        if current is not None:
            record = copy_record(current.data)
            used += len(canonical_json(record).encode("utf-8"))
            if used > max_bytes:
                raise ValidationError(f"Output exceeds max_bytes={max_bytes}")
            yield record


def transform_records(records: Iterable[dict], plan: TransformPlan) -> TransformResult:
    """Apply a full plan under bounded memory and publish no partial result."""
    rows = list(checked_rows(records, plan))
    for operation in plan.operations:
        transformed = apply_batch(rows, operation) if operation["op"] in GLOBAL_NAMES else row_step(rows, operation)
        rows = check_output(transformed, plan)
    output = [copy_record(row.data) for row in rows]
    lineage = {"plan_digest": plan.fingerprint, "output_count": len(output),
               "rows": [{"output_row": index, "source_rows": list(row.sources)} for index, row in enumerate(rows, 1)]}
    return TransformResult(output, lineage)
