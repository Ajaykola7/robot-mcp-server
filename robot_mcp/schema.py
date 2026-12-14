"""A small JSON Schema validator: just the keywords the tool schemas use.

Supported: type (object, string, number, integer, boolean), properties,
required, additionalProperties: false, enum, minimum, maximum, minLength.
"""
from __future__ import annotations

from typing import Any, List

_TYPES = {
    "object": lambda v: isinstance(v, dict),
    "string": lambda v: isinstance(v, str),
    # bool is a subclass of int in Python, but true/false are not numbers in JSON.
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
}


def validate(value: Any, schema: dict, path: str = "arguments") -> List[str]:
    """Return a list of problems, empty when the value fits the schema."""
    problems: List[str] = []
    expected = schema.get("type")
    if expected is not None:
        if expected not in _TYPES:
            raise ValueError("unsupported schema type %r" % (expected,))
        if not _TYPES[expected](value):
            return ["%s must be %s %s" % (path, "an" if expected[0] in "aeiou" else "a", expected)]

    if "enum" in schema and value not in schema["enum"]:
        problems.append("%s must be one of %s" % (path, ", ".join(repr(v) for v in schema["enum"])))

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value != value or value in (float("inf"), float("-inf")):
            problems.append("%s must be a finite number" % path)
        if "minimum" in schema and value < schema["minimum"]:
            problems.append("%s must be at least %s" % (path, schema["minimum"]))
        if "maximum" in schema and value > schema["maximum"]:
            problems.append("%s must be at most %s" % (path, schema["maximum"]))

    if isinstance(value, str) and len(value) < schema.get("minLength", 0):
        problems.append("%s must not be empty" % path)

    if isinstance(value, dict):
        properties = schema.get("properties", {})
        for name in schema.get("required", []):
            if name not in value:
                problems.append("%s is missing required field '%s'" % (path, name))
        for name, item in value.items():
            if name in properties:
                problems.extend(validate(item, properties[name], "%s.%s" % (path, name)))
            elif schema.get("additionalProperties") is False:
                problems.append("%s has unknown field '%s'" % (path, name))
    return problems
