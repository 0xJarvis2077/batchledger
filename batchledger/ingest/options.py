"""Validated resource policy shared by every source adapter."""

import codecs
from dataclasses import dataclass, fields

from batchledger.ingest.errors import IntakeError


@dataclass(frozen=True)
class ReadOptions:
    """Strict defaults; limits are positive integers and apply to the whole input.

    CSV cells remain strings. JSON objects retain JSON scalar/container types.
    Empty lines are errors unless ``skip_blank_lines`` is explicitly enabled.
    ``format`` overrides a file suffix; archive members retain their own suffixes.
    """

    format: str | None = None
    encoding: str = "utf-8-sig"
    delimiter: str = ","
    skip_blank_lines: bool = False
    max_file_bytes: int = 64 * 1024 * 1024
    max_rows: int = 1_000_000
    max_line_chars: int = 1_048_576
    max_field_chars: int = 1_048_576
    max_columns: int = 10_000
    max_json_bytes: int = 16 * 1024 * 1024
    max_json_depth: int = 64
    max_archive_members: int = 100
    max_archive_bytes: int = 256 * 1024 * 1024
    max_archive_metadata_bytes: int = 2 * 1024 * 1024
    max_compression_ratio: int = 100
    archive_member: str | None = None

    def __post_init__(self) -> None:
        for field in fields(self):
            if field.name.startswith("max_"):
                value = getattr(self, field.name)
                if type(value) is not int or value <= 0:
                    raise IntakeError(f"{field.name} must be a positive integer")
        if self.format not in (None, "csv", "jsonl", "json", "zip"):
            raise IntakeError("format must be csv, jsonl, json, zip, or None")
        if not isinstance(self.encoding, str) or not self.encoding:
            raise IntakeError("encoding must be a nonempty codec name")
        try:
            codecs.lookup(self.encoding)
            "".encode(self.encoding)
        except (LookupError, TypeError, ValueError) as exc:
            raise IntakeError("encoding is not a supported text codec") from exc
        if (
            not isinstance(self.delimiter, str)
            or len(self.delimiter) != 1
            or self.delimiter in '\r\n\x00"'
        ):
            raise IntakeError("delimiter must be one non-quote, non-newline character")
        if type(self.skip_blank_lines) is not bool:
            raise IntakeError("skip_blank_lines must be a boolean")
        if self.archive_member is not None and (
            not isinstance(self.archive_member, str) or not self.archive_member
        ):
            raise IntakeError("archive_member must be a nonempty name")
