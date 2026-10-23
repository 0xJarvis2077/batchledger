"""Bound JSON file admission by bytes actually read, before UTF-8 decoding."""

from pathlib import Path
from typing import Any

from batchledger.codec import parse_json
from batchledger.errors import ValidationError


def read_json_file(path: Path, max_bytes: int, limit_error: str) -> Any:
    """Read at most the budget plus one sentinel byte; never trust an earlier stat."""
    if type(max_bytes) is not int or max_bytes < 1:
        raise ValidationError("JSON input byte budget must be a positive integer")
    with Path(path).open("rb") as stream:
        raw = stream.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValidationError(limit_error)
    return parse_json(raw.decode("utf-8"))
