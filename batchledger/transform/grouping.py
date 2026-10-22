"""Deterministic grouped reduction with explicit null and numeric semantics."""

from collections.abc import Iterator
from typing import Any

from batchledger.codec import canonical_json
from batchledger.errors import ValidationError
from batchledger.transform.expressions import number
from batchledger.transform.ordering import record_key, sortable
from batchledger.transform.rows import Row, read_field
from batchledger.transform.validation import (
    choice,
    field,
    field_list,
    keys,
    object_value,
)


AGGREGATES = {"count", "sum", "mean", "min", "max", "first", "last", "count_distinct"}


def validate(operation: dict[str, Any]) -> None:
    """Aggregate outputs cannot overwrite group keys or each other."""
    keys(operation, {"op", "by", "aggregations"}, set(), "group")
    by = field_list(operation["by"], "group.by", allow_empty=True)
    aggregations = object_value(operation["aggregations"], "group.aggregations")
    if not aggregations:
        raise ValidationError("group.aggregations must not be empty")
    for alias, raw in aggregations.items():
        field(alias)
        if alias in by:
            raise ValidationError(f"Aggregation would overwrite group key: {alias}")
        spec = object_value(raw, "aggregation")
        name = choice(spec.get("op"), AGGREGATES, "aggregation.op")
        required = {"op"} if name == "count" else {"op", "field"}
        keys(spec, required, set(), "aggregation")
        if "field" in spec:
            field(spec["field"])


def reduce_values(rows: list[Row], spec: dict[str, Any]) -> Any:
    """Count counts rows; all other aggregates ignore null values."""
    name = spec["op"]
    if name == "count":
        return len(rows)
    values = [read_field(row.data, spec["field"]) for row in rows]
    values = [value for value in values if value is not None]
    if name == "count_distinct":
        return len({canonical_json(value) for value in values})
    if name in {"sum", "mean"}:
        numbers = [number(value) for value in values]
        try:
            total = number(sum(numbers))
            return (
                total
                if name == "sum"
                else (number(total / len(numbers)) if numbers else None)
            )
        except OverflowError as exc:
            raise ValidationError("Aggregate exceeds numeric range") from exc
    if not values:
        return None
    if name in {"min", "max"}:
        categories = {sortable(value)[0] for value in values}
        if len(categories) != 1:
            raise ValidationError("min/max require comparable values of one category")
        return min(values) if name == "min" else max(values)
    return values[0] if name == "first" else values[-1]


def group_rows(rows: list[Row], operation: dict[str, Any]) -> Iterator[Row]:
    """Order groups by canonical composite key and merge all source row identities."""
    groups: dict[str, list[Row]] = {}
    by = operation["by"]
    for row in rows:
        groups.setdefault(record_key(row.data, by), []).append(row)
    if not rows and not by:
        groups["[]"] = []
    for key in sorted(groups):
        members = groups[key]
        data = {name: members[0].data[name] for name in by}
        for alias, specification in operation["aggregations"].items():
            data[alias] = reduce_values(members, specification)
        sources = tuple(sorted({source for row in members for source in row.sources}))
        yield Row(data, sources)
