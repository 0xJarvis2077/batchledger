"""Record boundary validation and defensive JSON snapshots."""

import math
from collections.abc import Iterable
from typing import Any

from batchledger.codec import canonical_json, parse_json
from batchledger.errors import ValidationError


def snapshot_record(value: Any, maximum_bytes: int) -> tuple[dict[str, Any], bytes]:
    """Validate finite JSON, then return a detached record and canonical bytes.

    The depth and node checks precede serialization so cyclic structures and
    enormous non-JSON Python containers cannot evade byte-oriented limits.
    """
    if not isinstance(value, dict):
        raise ValidationError("Quality input records must be JSON objects")
    nodes = 0

    def visit(item: Any, depth: int, ancestors: frozenset[int]) -> None:
        nonlocal nodes
        nodes += 1
        if nodes > maximum_bytes:
            raise ValidationError("Quality record exceeds its size limit")
        if depth > 64:
            raise ValidationError("Quality record nesting exceeds 64 levels")
        if item is None or type(item) in (bool, int, str):
            return
        if type(item) is float:
            if not math.isfinite(item):
                raise ValidationError("Quality input contains non-finite numbers")
            return
        if isinstance(item, (list, dict)):
            identity = id(item)
            if identity in ancestors:
                raise ValidationError("Quality input contains a cyclic structure")
            following = ancestors | {identity}
            if isinstance(item, dict):
                if any(not isinstance(key, str) for key in item):
                    raise ValidationError("Quality record object keys must be strings")
                children: Iterable[Any] = item.values()
            else:
                children = item
            for child in children:
                visit(child, depth + 1, following)
            return
        raise ValidationError("Quality input contains a value outside JSON types")

    visit(value, 0, frozenset())
    encoded = canonical_json(value)
    try:
        payload = encoded.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValidationError(
            "Quality input contains an invalid Unicode surrogate"
        ) from exc
    if len(payload) > maximum_bytes:
        raise ValidationError("Quality record exceeds its byte limit")
    return parse_json(encoded), payload
