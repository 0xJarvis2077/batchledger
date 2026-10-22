"""Reproducible content receipts and structural verification of result evidence."""

from collections.abc import Iterable
import hashlib
import re
from typing import Any

from batchledger.codec import canonical_json
from batchledger.errors import IntegrityError, ValidationError
from batchledger.transform.rows import copy_record


def records_digest(records: Iterable[dict[str, Any]]) -> str:
    """SHA-256 of canonical UTF-8 JSON records, each followed by a newline."""
    hasher = hashlib.sha256()
    for record in records:
        hasher.update(canonical_json(record).encode("utf-8"))
        hasher.update(b"\n")
    return hasher.hexdigest()


def receipt(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Capture content identity and encoded size without timestamps or randomness."""
    return {
        "count": len(records),
        "digest": records_digest(records),
        "bytes": sum(len(canonical_json(row).encode("utf-8")) for row in records),
    }


def _nonnegative(value: Any, name: str) -> int:
    if type(value) is not int or value < 0:
        raise IntegrityError(f"{name} must be a nonnegative integer")
    return value


def _digest(value: Any, name: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise IntegrityError(f"{name} must be a lowercase SHA-256 digest")
    return value


def verify_receipt(records: list[dict], lineage: dict[str, Any]) -> None:
    """Check internal evidence consistency, not identity of an external author.

    Without input records this cannot prove that transformations were executed.
    A caller requiring semantic verification must rerun the declared plan.
    """
    required = {
        "version",
        "plan_digest",
        "input_count",
        "input_digest",
        "output_count",
        "output_digest",
        "output_bytes",
        "rows",
        "stages",
    }
    if not isinstance(lineage, dict) or set(lineage) != required:
        raise IntegrityError("Lineage has missing or unknown fields")
    if type(lineage["version"]) is not int or lineage["version"] != 1:
        raise IntegrityError("Unsupported lineage version")
    _digest(lineage["plan_digest"], "plan_digest")
    input_digest = _digest(lineage["input_digest"], "input_digest")
    output_digest = _digest(lineage["output_digest"], "output_digest")
    input_count = _nonnegative(lineage["input_count"], "input_count")
    output_count = _nonnegative(lineage["output_count"], "output_count")
    output_bytes = _nonnegative(lineage["output_bytes"], "output_bytes")
    try:
        if not isinstance(records, list):
            raise ValidationError("Output must be a list of records")
        for record in records:
            copy_record(record)
        actual = receipt(records)
    except (ValidationError, UnicodeError) as exc:
        raise IntegrityError("Output records are not canonical JSON") from exc
    if actual != {
        "count": output_count,
        "digest": output_digest,
        "bytes": output_bytes,
    }:
        raise IntegrityError("Output records do not match their receipt")
    mappings = lineage["rows"]
    if not isinstance(mappings, list) or len(mappings) != output_count:
        raise IntegrityError("Lineage must contain one mapping per output row")
    for index, mapping in enumerate(mappings, 1):
        if not isinstance(mapping, dict) or set(mapping) != {
            "output_row",
            "source_rows",
        }:
            raise IntegrityError("Invalid row lineage mapping")
        if type(mapping["output_row"]) is not int or mapping["output_row"] != index:
            raise IntegrityError(
                "Output row identities must be contiguous and one-based"
            )
        sources = mapping["source_rows"]
        if not isinstance(sources, list):
            raise IntegrityError("source_rows must be a list")
        if any(
            type(source) is not int or source < 1 or source > input_count
            for source in sources
        ):
            raise IntegrityError("Source row identity is outside input bounds")
        if sources != sorted(set(sources)):
            raise IntegrityError("Source row identities must be sorted and unique")
    stages = lineage["stages"]
    if not isinstance(stages, list):
        raise IntegrityError("stages must be a list")
    previous_digest, previous_count = input_digest, input_count
    previous_bytes = output_bytes
    for index, stage in enumerate(stages, 1):
        expected = {
            "index",
            "op",
            "operation_digest",
            "input_count",
            "input_digest",
            "output_count",
            "output_digest",
            "output_bytes",
        }
        if not isinstance(stage, dict) or set(stage) != expected:
            raise IntegrityError("Invalid stage receipt")
        if type(stage["index"]) is not int or stage["index"] != index:
            raise IntegrityError("Stage identities must be contiguous and one-based")
        if not isinstance(stage["op"], str) or not stage["op"]:
            raise IntegrityError("Stage operation must be named")
        _digest(stage["operation_digest"], "operation_digest")
        _digest(stage["input_digest"], "stage input_digest")
        _nonnegative(stage["input_count"], "stage input_count")
        if (
            stage["input_digest"] != previous_digest
            or stage["input_count"] != previous_count
        ):
            raise IntegrityError("Stage receipt chain is discontinuous")
        previous_digest = _digest(stage["output_digest"], "stage output_digest")
        previous_count = _nonnegative(stage["output_count"], "stage output_count")
        previous_bytes = _nonnegative(stage["output_bytes"], "stage output_bytes")
    if (previous_digest, previous_count, previous_bytes) != (
        output_digest,
        output_count,
        output_bytes,
    ):
        raise IntegrityError("Final stage does not match output receipt")
