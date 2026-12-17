"""Small JSON Schema subset used at the Recipe boundary.

We deliberately do not add a full JSON Schema dependency for S3.0. The registry
needs a hard, repeatable gate for the constructs we actually use: objects,
arrays, scalar types, required fields, enums, length and range constraints.

Adding another dependency would be easy; owning a tiny validator makes the
failure messages and the supported vocabulary explicit. If a future Recipe
needs ``$ref`` or nested conditionals, add them here with tests rather than
silently accepting a schema the runtime ignores.
"""

from __future__ import annotations

from typing import Any


class SchemaError(ValueError):
    """A value does not satisfy the declared JSON schema."""

    def __init__(self, path: str, message: str) -> None:
        self.path = path
        self.message = message
        super().__init__(f"{path}: {message}")


def validate(value: Any, schema: dict[str, Any], *, path: str = "$") -> None:
    if not schema:
        return

    expected = schema.get("type")
    if expected is not None:
        _validate_type(value, expected, path)

    if "enum" in schema and value not in schema["enum"]:
        raise SchemaError(path, f"must be one of {schema['enum']!r}")

    if "const" in schema and value != schema["const"]:
        raise SchemaError(path, f"must equal {schema['const']!r}")

    if isinstance(value, str):
        if "minLength" in schema and len(value) < int(schema["minLength"]):
            raise SchemaError(path, f"length must be >= {schema['minLength']}")
        if "maxLength" in schema and len(value) > int(schema["maxLength"]):
            raise SchemaError(path, f"length must be <= {schema['maxLength']}")

    if _is_number(value):
        if "minimum" in schema and value < schema["minimum"]:
            raise SchemaError(path, f"must be >= {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            raise SchemaError(path, f"must be <= {schema['maximum']}")

    if isinstance(value, dict):
        _validate_object(value, schema, path)

    if isinstance(value, list):
        _validate_array(value, schema, path)

    if "anyOf" in schema:
        _validate_any_of(value, schema["anyOf"], path)
    if "oneOf" in schema:
        matches = 0
        for candidate in schema["oneOf"]:
            try:
                validate(value, candidate, path=path)
            except SchemaError:
                continue
            matches += 1
        if matches != 1:
            raise SchemaError(path, "must match exactly one oneOf branch")


def _validate_type(value: Any, expected: str | list[str], path: str) -> None:
    choices = expected if isinstance(expected, list) else [expected]
    for choice in choices:
        if choice == "null" and value is None:
            return
        if choice == "object" and isinstance(value, dict):
            return
        if choice == "array" and isinstance(value, list):
            return
        if choice == "string" and isinstance(value, str):
            return
        if choice == "integer" and isinstance(value, int) and not isinstance(value, bool):
            return
        if choice == "number" and _is_number(value):
            return
        if choice == "boolean" and isinstance(value, bool):
            return
    raise SchemaError(path, f"expected {expected!r}, got {type(value).__name__}")


def _validate_object(value: dict[str, Any], schema: dict[str, Any], path: str) -> None:
    properties = schema.get("properties", {})
    required = schema.get("required", [])
    for key in required:
        if key not in value:
            raise SchemaError(f"{path}.{key}", "is required")
    for key, child in properties.items():
        if key in value:
            validate(value[key], child, path=f"{path}.{key}")

    additional = schema.get("additionalProperties", True)
    extras = set(value) - set(properties)
    if additional is False and extras:
        raise SchemaError(path, f"unexpected properties: {sorted(extras)!r}")
    if isinstance(additional, dict):
        for key in extras:
            validate(value[key], additional, path=f"{path}.{key}")


def _validate_array(value: list[Any], schema: dict[str, Any], path: str) -> None:
    if "minItems" in schema and len(value) < int(schema["minItems"]):
        raise SchemaError(path, f"must contain at least {schema['minItems']} items")
    if "maxItems" in schema and len(value) > int(schema["maxItems"]):
        raise SchemaError(path, f"must contain at most {schema['maxItems']} items")
    item_schema = schema.get("items")
    if isinstance(item_schema, dict):
        for index, item in enumerate(value):
            validate(item, item_schema, path=f"{path}[{index}]")


def _validate_any_of(value: Any, schemas: list[dict[str, Any]], path: str) -> None:
    for candidate in schemas:
        try:
            validate(value, candidate, path=path)
            return
        except SchemaError:
            pass
    raise SchemaError(path, "must match at least one anyOf branch")


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def schema_to_shape(schema: dict[str, Any]) -> Any:
    """Best-effort shape for the stub provider's synthetic JSON.

    This is only for offline tests. A real provider receives the schema in the
    prompt; the shape is never treated as the output contract.
    """
    if not schema:
        return "str"
    schema_type = schema.get("type")
    if isinstance(schema_type, list):
        schema_type = schema_type[0] if schema_type else None
    if schema_type == "object":
        properties = schema.get("properties", {})
        return {key: schema_to_shape(child) for key, child in properties.items()}
    if schema_type == "array":
        return [schema_to_shape(schema.get("items", {}))]
    if schema_type == "integer":
        return "int"
    if schema_type == "number":
        return "float"
    if schema_type == "boolean":
        return "bool"
    if schema_type == "null":
        return "null"
    return "str"


__all__ = ["SchemaError", "schema_to_shape", "validate"]
