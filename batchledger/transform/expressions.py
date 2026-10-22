"""A small JSON expression tree with explicit types and bounded structure."""

import math
import operator
from typing import Any

from batchledger.codec import canonical_json
from batchledger.errors import ValidationError
from batchledger.transform.rows import json_value, read_field
from batchledger.transform.text_budget import string_bytes
from batchledger.transform.validation import field, object_value


ARITHMETIC = {
    "add": operator.add,
    "subtract": operator.sub,
    "multiply": operator.mul,
    "divide": operator.truediv,
    "modulo": operator.mod,
}
COMPARISONS = {
    "lt": operator.lt,
    "le": operator.le,
    "gt": operator.gt,
    "ge": operator.ge,
}


def validate(expression: Any) -> None:
    """Reject unknown syntax, excessive nesting, and invalid literal data."""
    count = 0

    def visit(node: Any, depth: int) -> None:
        nonlocal count
        count += 1
        if depth > 16 or count > 256:
            raise ValidationError("Expression exceeds depth 16 or node count 256")
        value = object_value(node, "expression")
        if len(value) != 1:
            raise ValidationError("Expression must contain exactly one operator")
        name, argument = next(iter(value.items()))
        if name == "literal":
            json_value(argument)
            canonical_json(argument)
        elif name in {"field", "exists"}:
            field(argument, name)
        elif name in {"not", "is_null"}:
            visit(argument, depth + 1)
        elif name in ARITHMETIC or name in COMPARISONS or name in {"eq", "ne"}:
            if not isinstance(argument, list) or len(argument) != 2:
                raise ValidationError(f"{name} requires two expression arguments")
            for child in argument:
                visit(child, depth + 1)
        elif name in {"and", "or", "concat", "coalesce"}:
            if not isinstance(argument, list) or not argument or len(argument) > 32:
                raise ValidationError(f"{name} requires 1 to 32 arguments")
            for child in argument:
                visit(child, depth + 1)
        elif name == "if":
            if not isinstance(argument, list) or len(argument) != 3:
                raise ValidationError("if requires condition, true value, false value")
            for child in argument:
                visit(child, depth + 1)
        else:
            raise ValidationError(f"Unsupported expression operator: {name}")

    visit(expression, 0)


def boolean(value: Any) -> bool:
    """Predicates are strict booleans, never Python truthiness."""
    if type(value) is not bool:
        raise ValidationError("Predicate must evaluate to a boolean")
    return value


def number(value: Any) -> int | float:
    """Arithmetic excludes booleans, nulls and non-finite floats."""
    if type(value) not in (int, float) or (
        type(value) is float and not math.isfinite(value)
    ):
        raise ValidationError("Arithmetic requires finite numbers")
    return value


def evaluate(
    expression: dict[str, Any], record: dict[str, Any], max_bytes: int | None = None
) -> Any:
    """Evaluate a prevalidated tree; lazy operators do not inspect unused branches."""
    name, argument = next(iter(expression.items()))

    def child_value(child: dict[str, Any]) -> Any:
        return evaluate(child, record, max_bytes)

    if name == "literal":
        return argument
    if name == "field":
        return read_field(record, argument)
    if name == "exists":
        return argument in record
    if name == "not":
        return not boolean(child_value(argument))
    if name == "is_null":
        return child_value(argument) is None
    if name == "if":
        selected = argument[1] if boolean(child_value(argument[0])) else argument[2]
        return child_value(selected)
    if name == "and":
        return all(boolean(child_value(child)) for child in argument)
    if name == "or":
        return any(boolean(child_value(child)) for child in argument)
    if name == "coalesce":
        for child in argument:
            value = child_value(child)
            if value is not None:
                return value
        return None
    values = [child_value(child) for child in argument]
    if name in ARITHMETIC:
        left, right = (number(value) for value in values)
        try:
            return number(ARITHMETIC[name](left, right))
        except (ZeroDivisionError, OverflowError) as exc:
            raise ValidationError(
                f"{name} is undefined or exceeds numeric range"
            ) from exc
    if name in {"eq", "ne"}:
        equal = canonical_json(values[0]) == canonical_json(values[1])
        return equal if name == "eq" else not equal
    if name in COMPARISONS:
        left, right = values
        numeric = type(left) in (int, float) and type(right) in (int, float)
        if not numeric and not (isinstance(left, str) and isinstance(right, str)):
            raise ValidationError("Ordering compares two numbers or two strings")
        return COMPARISONS[name](left, right)
    if name == "concat":
        if not all(isinstance(value, str) for value in values):
            raise ValidationError("concat requires string arguments")
        if max_bytes is not None:
            projected = 2 + sum(string_bytes(value) - 2 for value in values)
            if projected > max_bytes:
                raise ValidationError("concat output exceeds max_bytes")
        return "".join(values)
    raise ValidationError(f"Unsupported expression operator: {name}")
