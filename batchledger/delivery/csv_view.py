"""Deterministic CSV presentation that preserves authoritative JSON separately."""

from collections.abc import Iterable, Iterator
import csv
import io
from typing import Any

from batchledger.codec import canonical_json
from batchledger.errors import ValidationError


def csv_cell(value: Any, formula_escape: bool = True) -> str:
    """Encode nested values as JSON and optionally neutralize formula prefixes.

    Strings beginning with spreadsheet formula prefixes, tab, CR or LF are
    prefixed with an apostrophe. Leading whitespace is inspected as well. This
    is a presentation transformation; JSONL preserves the exact original value.
    """
    if value is None:
        result = ""
    elif isinstance(value, str):
        result = value
    elif type(value) is bool:
        result = "true" if value else "false"
    else:
        result = canonical_json(value)
    suspicious = result.startswith(("\t", "\r", "\n")) or result.lstrip().startswith(
        ("=", "+", "-", "@")
    )
    if formula_escape and isinstance(value, str) and suspicious:
        return "'" + result
    return result


def csv_lines(
    records: Iterable[dict], columns: list[str], formula_escape: bool = True
) -> Iterator[bytes]:
    """Yield UTF-8 CSV rows with fixed LF endings and header-first order."""
    header = csv_headers(columns, formula_escape)
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n", quoting=csv.QUOTE_MINIMAL)

    def encoded_row(values: list[str]) -> bytes:
        buffer.seek(0)
        buffer.truncate(0)
        writer.writerow(values)
        return buffer.getvalue().encode("utf-8")

    yield encoded_row(header)
    for record in records:
        unexpected = set(record) - set(columns)
        if unexpected:
            raise ValidationError("CSV columns do not cover every record field")
        yield encoded_row(
            [csv_cell(record.get(column), formula_escape) for column in columns]
        )


def csv_headers(columns: list[str], formula_escape: bool = True) -> list[str]:
    """Reject ambiguous column names after applying the presentation policy."""
    header = [csv_cell(column, formula_escape) for column in columns]
    if len(header) != len(set(header)):
        raise ValidationError("CSV header names collide after formula escaping")
    return header
