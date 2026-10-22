"""Exact canonical JSON string sizes without allocating expanded text."""

from batchledger.codec import canonical_json
from batchledger.errors import ValidationError


def string_bytes(value: str) -> int:
    """Count quoted JSON UTF-8 bytes, including escapes, in constant extra space."""
    size = 2
    for character in value:
        point = ord(character)
        if character in '"\\\b\f\n\r\t':
            size += 2
        elif point < 32:
            size += 6
        elif point < 128:
            size += 1
        elif point < 2048:
            size += 2
        elif 0xD800 <= point <= 0xDFFF:
            raise ValidationError("JSON strings must be valid UTF-8")
        elif point < 65536:
            size += 3
        else:
            size += 4
    return size


def available_value_bytes(record: dict, target: str, max_bytes: int) -> int:
    """Reserve the existing row and target key before constructing a new value."""
    retained = {name: value for name, value in record.items() if name != target}
    occupied = len(canonical_json(retained).encode("utf-8"))
    occupied += string_bytes(target) + 1 + bool(retained)
    return max_bytes - occupied


def replace_bounded(
    value: str, old: str, new: str, count: int, max_bytes: int | None
) -> str:
    """Reject oversized literal replacement before invoking str.replace."""
    matches = value.count(old)
    if count >= 0:
        matches = min(matches, count)
    if max_bytes is not None:
        projected = string_bytes(value) + matches * (
            string_bytes(new) - string_bytes(old)
        )
        if projected > max_bytes:
            raise ValidationError("Replacement output exceeds max_bytes")
    # Passing the actual match count also avoids overflow from arbitrary Python
    # integer counts while preserving the documented nonnegative-count behavior.
    return value.replace(old, new, matches)
