"""Finite JSON records with duplicate-key, depth, and allocation safeguards."""

from collections.abc import Iterator
import math
from typing import Any, TextIO

from batchledger.codec import parse_json
from batchledger.errors import ValidationError
from batchledger.ingest.errors import IntakeError, IntakeLimitError
from batchledger.ingest.options import ReadOptions
from batchledger.ingest.streams import bounded_lines


def _check_nesting(text: str, limit: int, source: str, line: int | None) -> None:
    depth = 0
    quoted = False
    escaped = False
    for character in text:
        if quoted:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                quoted = False
        elif character == '"':
            quoted = True
        elif character in "[{":
            depth += 1
            if depth > limit:
                raise IntakeLimitError(
                    "JSON nesting exceeds depth limit", source=source, line=line
                )
        elif character in "]}":
            depth -= 1


def validate_record(
    value: Any, options: ReadOptions, source: str, line: int | None = None
) -> dict:
    """Enforce object records, finite values, and bounded keys/cells iteratively."""
    if not isinstance(value, dict):
        raise IntakeError("each record must be a JSON object", source=source, line=line)
    pending: list[tuple[Any, int]] = [(value, 1)]
    while pending:
        item, depth = pending.pop()
        if isinstance(item, (dict, list)) and depth > options.max_json_depth:
            raise IntakeLimitError(
                "JSON nesting exceeds depth limit", source=source, line=line
            )
        if isinstance(item, dict):
            if len(item) > options.max_columns:
                raise IntakeLimitError(
                    "JSON object exceeds column limit", source=source, line=line
                )
            for key, child in item.items():
                if not isinstance(key, str):
                    raise IntakeError(
                        "JSON object keys must be strings", source=source, line=line
                    )
                if len(key) > options.max_field_chars:
                    raise IntakeLimitError(
                        "JSON key exceeds character limit", source=source, line=line
                    )
                try:
                    key.encode("utf-8")
                except UnicodeEncodeError as exc:
                    raise IntakeError(
                        "JSON keys must contain valid Unicode", source=source, line=line
                    ) from exc
                pending.append((child, depth + 1))
        elif isinstance(item, list):
            pending.extend((child, depth + 1) for child in item)
        elif isinstance(item, str):
            if len(item) > options.max_field_chars:
                raise IntakeLimitError(
                    "JSON string exceeds character limit", source=source, line=line
                )
            try:
                item.encode("utf-8")
            except UnicodeEncodeError as exc:
                raise IntakeError(
                    "JSON strings must contain valid Unicode", source=source, line=line
                ) from exc
        elif isinstance(item, float):
            if not math.isfinite(item):
                raise IntakeError(
                    "JSON numbers must be finite", source=source, line=line
                )
        elif item is not None and type(item) not in (bool, int):
            raise IntakeError("unsupported record value", source=source, line=line)
    return value


def _parse(
    text: str,
    options: ReadOptions,
    source: str,
    line: int | None,
    *,
    array: bool = False,
) -> Any:
    _check_nesting(text, options.max_json_depth + int(array), source, line)
    try:
        return parse_json(text)
    except ValidationError as exc:
        raise IntakeError(
            "invalid strict JSON syntax or duplicate keys", source=source, line=line
        ) from exc


def jsonl_records(text: TextIO, options: ReadOptions, source: str) -> Iterator[dict]:
    """Parse one object per physical line; consume at most one bounded line ahead."""
    count = 0
    for number, line in enumerate(
        bounded_lines(text, options.max_line_chars, source), start=1
    ):
        if number == 1:
            line = line.removeprefix("\ufeff")
        if not line.strip():
            if options.skip_blank_lines:
                continue
            raise IntakeError(
                "blank JSONL lines are not permitted", source=source, line=number
            )
        count += 1
        if count > options.max_rows:
            raise IntakeLimitError(
                "source exceeds row limit", source=source, line=number
            )
        value = _parse(line, options, source, number)
        yield validate_record(value, options, source, number)


def json_records(text: TextIO, options: ReadOptions, source: str) -> Iterator[dict]:
    """Parse an explicitly size-bounded JSON array; JSONL is the streaming format.

    The path dispatch also enforces ``max_json_bytes`` on raw bytes before decode.
    This character limit provides a second bound for callers supplying text streams.
    """
    document = text.read(options.max_json_bytes + 1)
    if len(document) > options.max_json_bytes:
        raise IntakeLimitError("JSON document exceeds size limit", source=source)
    document = document.removeprefix("\ufeff")
    value = _parse(document, options, source, None, array=True)
    if not isinstance(value, list):
        raise IntakeError("JSON source must contain an array of objects", source=source)
    if len(value) > options.max_rows:
        raise IntakeLimitError("source exceeds row limit", source=source)
    for number, record in enumerate(value, start=1):
        yield validate_record(record, options, source, number)
