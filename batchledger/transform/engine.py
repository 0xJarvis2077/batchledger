"""Bounded deterministic execution with all-or-error materialized results."""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from batchledger.codec import canonical_json, digest
from batchledger.errors import IntegrityError, ValidationError
from batchledger.transform.lineage import receipt, verify_receipt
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


def row_step(
    rows: Iterable[Row], operation: dict[str, Any], max_bytes: int | None = None
) -> Iterator[Row]:
    """Wrap row-local failures with stable source location."""
    used = 0
    for row in rows:
        try:
            operation_budget = max_bytes
            # A text replacement is the final row value, so prior output consumes
            # its budget. Expression strings are temporary (e.g. a filter can
            # compare and discard them); their bound remains the full row budget.
            if operation["op"] == "text" and operation_budget is not None:
                operation_budget -= used
            data = apply(row.data, operation, operation_budget)
        except ValidationError as exc:
            source = row.sources[0] if row.sources else "aggregate"
            raise ValidationError(f"Row {source}: {exc}") from exc
        if data is not None:
            if max_bytes is not None:
                used += len(canonical_json(data).encode("utf-8"))
            yield row.with_data(data)


def iter_transformed(records: Iterable[dict], plan: TransformPlan) -> Iterator[dict]:
    """Stream row-local plans; global operations require transform_records."""
    operations = plan.operations
    if any(operation["op"] in GLOBAL_NAMES for operation in operations):
        raise ValidationError("Global operations require transform_records")
    used = 0
    max_bytes = plan.max_bytes
    for row in checked_rows(records, plan):
        current: Row | None = row
        for operation in operations:
            if current is None:
                break
            result = list(row_step([current], operation, max_bytes))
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
    initial = receipt([row.data for row in rows])
    previous = initial
    stages = []
    for index, operation in enumerate(plan.operations, 1):
        transformed = (
            apply_batch(rows, operation)
            if operation["op"] in GLOBAL_NAMES
            else row_step(rows, operation, plan.max_bytes)
        )
        rows = check_output(transformed, plan)
        current = receipt([row.data for row in rows])
        stages.append(
            {
                "index": index,
                "op": operation["op"],
                "operation_digest": digest(operation),
                "input_count": previous["count"],
                "input_digest": previous["digest"],
                "output_count": current["count"],
                "output_digest": current["digest"],
                "output_bytes": current["bytes"],
            }
        )
        previous = current
    output = [copy_record(row.data) for row in rows]
    lineage = {
        "version": 1,
        "plan_digest": plan.fingerprint,
        "input_count": initial["count"],
        "input_digest": initial["digest"],
        "output_count": previous["count"],
        "output_digest": previous["digest"],
        "output_bytes": previous["bytes"],
        "stages": stages,
        "rows": [
            {"output_row": index, "source_rows": list(row.sources)}
            for index, row in enumerate(rows, 1)
        ],
    }
    return TransformResult(output, lineage)


def verify_result(result: TransformResult, plan: TransformPlan | None = None) -> None:
    """Verify a result receipt and optionally match it to the expected plan."""
    verify_receipt(result.records, result.lineage)
    if plan is None:
        return
    if result.lineage["plan_digest"] != plan.fingerprint:
        raise IntegrityError("Result was produced for a different plan")
    stages = result.lineage["stages"]
    if len(stages) != len(plan.operations):
        raise IntegrityError("Result stage count differs from plan")
    for operation, stage in zip(plan.operations, stages):
        if (
            digest(operation) != stage["operation_digest"]
            or operation["op"] != stage["op"]
        ):
            raise IntegrityError("Result stage differs from plan operation")


def replay_result(
    records: Iterable[dict], plan: TransformPlan, expected: TransformResult
) -> TransformResult:
    """Recompute transformations and require exact content and lineage equality."""
    verify_result(expected, plan)
    actual = transform_records(records, plan)
    if actual != expected:
        raise IntegrityError("Replay differs from expected records or lineage")
    return actual
