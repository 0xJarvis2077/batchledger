"""Strict CSV records without process-global parser limits or silent coercion."""

from collections.abc import Iterator
from typing import TextIO

from batchledger.ingest.errors import IntakeError, IntakeLimitError
from batchledger.ingest.options import ReadOptions
from batchledger.ingest.streams import bounded_lines


def csv_rows(
    text: TextIO, options: ReadOptions, source: str
) -> Iterator[tuple[int, list[str]]]:
    """Parse comma-separated rows with doubled quotes and physical newlines.

    A local state machine lets different callers use different field budgets.
    Unquoted quotes and trailing text after a closing quote are errors. Newlines
    within a quoted cell retain their original LF/CRLF representation.
    """
    fields: list[str] = []
    cell: list[str] = []
    state = "start"
    first_line = 1
    line_number = 0

    def append(value: str) -> None:
        cell.extend(value)
        if len(cell) > options.max_field_chars:
            raise IntakeLimitError(
                "CSV field exceeds character limit", source=source, line=first_line
            )

    def finish_cell() -> None:
        fields.append("".join(cell))
        cell.clear()
        if len(fields) > options.max_columns:
            raise IntakeLimitError(
                "CSV row exceeds column limit", source=source, line=first_line
            )

    for line_number, line in enumerate(
        bounded_lines(text, options.max_line_chars, source), start=1
    ):
        if line_number == 1:
            line = line.removeprefix("\ufeff")
        newline = ""
        if line.endswith("\r\n"):
            line, newline = line[:-2], "\r\n"
        elif line.endswith(("\r", "\n")):
            line, newline = line[:-1], line[-1:]
        for character in line:
            if state == "quoted":
                if character == '"':
                    state = "closed"
                else:
                    append(character)
            elif state == "closed":
                if character == '"':
                    append('"')
                    state = "quoted"
                elif character == options.delimiter:
                    finish_cell()
                    state = "start"
                else:
                    raise IntakeError(
                        "unexpected text after closing CSV quote",
                        source=source,
                        line=line_number,
                    )
            elif character == options.delimiter:
                finish_cell()
                state = "start"
            elif character == '"':
                if state != "start":
                    raise IntakeError(
                        "quote inside an unquoted CSV field",
                        source=source,
                        line=line_number,
                    )
                state = "quoted"
            else:
                append(character)
                state = "unquoted"
        if newline:
            if state == "quoted":
                append(newline)
            else:
                if fields or cell or state != "start":
                    finish_cell()
                yield first_line, fields
                fields = []
                state = "start"
                first_line = line_number + 1
    if state == "quoted":
        raise IntakeError(
            "unterminated quoted CSV field", source=source, line=first_line
        )
    if fields or cell or state != "start":
        finish_cell()
        yield first_line, fields


def csv_records(text: TextIO, options: ReadOptions, source: str) -> Iterator[dict]:
    """Yield objects with exact, nonempty, unique header names and string cells."""
    headers: list[str] | None = None
    count = 0
    for line, values in csv_rows(text, options, source):
        if not values:
            if options.skip_blank_lines:
                continue
            raise IntakeError(
                "blank CSV rows are not permitted", source=source, line=line
            )
        if headers is None:
            values[0] = values[0].removeprefix("\ufeff")
            if any(not name.strip() for name in values):
                raise IntakeError(
                    "CSV headers must be nonempty", source=source, line=line
                )
            if len(set(values)) != len(values):
                raise IntakeError(
                    "CSV headers must be unique", source=source, line=line
                )
            headers = values
            continue
        if len(values) != len(headers):
            raise IntakeError(
                f"CSV row has {len(values)} cells; expected {len(headers)}",
                source=source,
                line=line,
            )
        count += 1
        if count > options.max_rows:
            raise IntakeLimitError("source exceeds row limit", source=source, line=line)
        yield dict(zip(headers, values))
    if headers is None:
        raise IntakeError("CSV source has no header", source=source)
