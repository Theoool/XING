"""JSONB 判据字段的安全读取器。"""

from __future__ import annotations


def json_strings(value: object) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return [str(item) for item in value]


def json_float(value: object, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        return float(str(value))
    except ValueError:
        return default


__all__ = ["json_float", "json_strings"]
