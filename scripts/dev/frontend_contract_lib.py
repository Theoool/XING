"""OpenAPI ⇄ TypeScript 结构契约检查工具。

TypeScript 编译器负责把前端泛型/参数解析成真实类型（含别名、交叉类型与引用），
这里只负责把 OpenAPI schema 归一化并做结构化比较。前端允许只声明用到的字段；
但已声明的字段必须存在、类型/枚举/可空性一致，请求体还必须覆盖后端必填字段。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any


@dataclass
class TypeView:
    kind: str = "any"  # any/string/number/boolean/array/object/null/union
    nullable: bool = False
    props: dict[str, TypeView] = field(default_factory=dict)
    required: set[str] = field(default_factory=set)
    items: TypeView | None = None
    enum: list[Any] | None = None
    alternatives: list[TypeView] = field(default_factory=list)
    allows_extra: bool = False


def _ref_name(ref: str) -> str:
    return ref.rsplit("/", 1)[-1]


def build_view(spec: dict[str, Any], schema: Any, seen: frozenset[str] = frozenset()) -> TypeView:
    if not isinstance(schema, dict):
        return TypeView()
    ref = schema.get("$ref")
    if isinstance(ref, str):
        if ref in seen:
            return TypeView()
        target = spec.get("components", {}).get("schemas", {}).get(_ref_name(ref))
        return build_view(spec, target, seen | {ref}) if target is not None else TypeView()

    if "allOf" in schema and isinstance(schema["allOf"], list):
        views = [build_view(spec, item, seen) for item in schema["allOf"]]
        if views:
            return _merge_all(views)

    for key in ("anyOf", "oneOf"):
        if key in schema and isinstance(schema[key], list):
            parts = [build_view(spec, item, seen) for item in schema[key]]
            nullable = any(part.kind == "null" for part in parts) or bool(schema.get("nullable"))
            non_null = [part for part in parts if part.kind != "null"]
            if not non_null:
                return TypeView(kind="null")
            if len(non_null) == 1:
                return replace(non_null[0], nullable=non_null[0].nullable or nullable)
            merged_enum = _merged_enum(non_null)
            return TypeView(
                kind="union",
                nullable=nullable,
                alternatives=non_null,
                enum=merged_enum,
            )

    raw_type = schema.get("type")
    nullable = bool(schema.get("nullable"))
    types: list[str] = []
    if isinstance(raw_type, list):
        types = [str(item) for item in raw_type]
        if "null" in types:
            nullable = True
            types = [item for item in types if item != "null"]
    elif isinstance(raw_type, str):
        types = [raw_type]

    enum = schema.get("enum") if isinstance(schema.get("enum"), list) else None
    if enum is not None:
        if None in enum:
            nullable = True
            enum = [item for item in enum if item is not None]
        if not types:
            values = [item for item in enum if item is not None]
            if values and all(isinstance(item, bool) for item in values):
                types = ["boolean"]
            elif values and all(
                isinstance(item, (int, float)) and not isinstance(item, bool) for item in values
            ):
                types = ["number"]
            elif values and all(isinstance(item, str) for item in values):
                types = ["string"]

    kind = types[0] if types else ""
    if not kind and ("properties" in schema or "additionalProperties" in schema):
        kind = "object"
    elif not kind and "items" in schema:
        kind = "array"

    if kind == "object":
        props = {
            str(name): build_view(spec, child, seen)
            for name, child in (schema.get("properties") or {}).items()
            if isinstance(child, dict)
        }
        required = {str(item) for item in (schema.get("required") or [])}
        extra = schema.get("additionalProperties")
        allows_extra = bool(extra) or isinstance(extra, dict)
        if not props and not allows_extra:
            allows_extra = True
        return TypeView(
            kind="object",
            nullable=nullable,
            props=props,
            required=required,
            enum=enum,
            allows_extra=allows_extra,
        )
    if kind in {"number", "integer"}:
        return TypeView(kind="number", nullable=nullable, enum=enum)
    if kind in {"string", "boolean", "array"}:
        items = build_view(spec, schema.get("items"), seen) if kind == "array" else None
        return TypeView(kind=kind, nullable=nullable, items=items, enum=enum)
    if kind == "null":
        return TypeView(kind="null")
    if not kind and enum:
        return TypeView(kind="string", nullable=nullable, enum=enum)
    return TypeView(nullable=nullable, enum=enum)


def _merged_enum(views: list[TypeView]) -> list[Any] | None:
    if not views or any(view.enum is None for view in views):
        return None
    values: list[Any] = []
    for view in views:
        for value in view.enum or []:
            if value not in values:
                values.append(value)
    return values


def _merge_all(views: list[TypeView]) -> TypeView:
    if len(views) == 1:
        return views[0]
    if all(view.kind == "object" for view in views):
        props: dict[str, TypeView] = {}
        required: set[str] = set()
        allows_extra = False
        nullable = False
        for view in views:
            props.update(view.props)
            required |= view.required
            allows_extra = allows_extra or view.allows_extra
            nullable = nullable or view.nullable
        return TypeView(
            kind="object",
            nullable=nullable,
            props=props,
            required=required,
            allows_extra=allows_extra,
        )
    first = views[0]
    for view in views[1:]:
        if view.kind != first.kind:
            return TypeView(kind="union", alternatives=views)
        first = replace(
            first,
            nullable=first.nullable or view.nullable,
            enum=_intersect_enum(first.enum, view.enum),
        )
    return first


def _intersect_enum(left: list[Any] | None, right: list[Any] | None) -> list[Any] | None:
    if left is None:
        return right
    if right is None:
        return left
    return [item for item in left if item in right]


def _ts_nullable(shape: dict[str, Any]) -> bool:
    if shape.get("kind") == "null":
        return True
    if shape.get("kind") == "union":
        return any(_ts_nullable(member) for member in shape.get("members", []))
    return False


def _ts_undefined(shape: dict[str, Any]) -> bool:
    if shape.get("kind") == "undefined":
        return True
    if shape.get("kind") == "union":
        return any(_ts_undefined(member) for member in shape.get("members", []))
    return False


def _ts_non_null(shape: dict[str, Any]) -> list[dict[str, Any]]:
    if shape.get("kind") == "union":
        return [
            member
            for member in shape.get("members", [])
            if not _ts_nullable(member) and not _ts_undefined(member)
        ]
    return [] if _ts_undefined(shape) else [shape]


def _literal_matches(value: Any, view: TypeView) -> bool:
    if view.kind == "union":
        return any(_literal_matches(value, alt) for alt in view.alternatives)
    if view.enum is not None:
        return value in view.enum
    if isinstance(value, bool):
        return view.kind in {"any", "boolean"}
    if isinstance(value, (int, float)):
        return view.kind in {"any", "number"}
    if isinstance(value, str):
        return view.kind in {"any", "string"}
    return view.kind == "any"


def matches(ts: dict[str, Any], view: TypeView) -> bool:
    kind = str(ts.get("kind") or "unknown")
    if kind in {"any", "unknown", "never", "cyclic", "other"}:
        return True
    if kind == "union":
        if _ts_nullable(ts) and not view.nullable:
            return False
        return all(matches(member, view) for member in _ts_non_null(ts))
    if kind == "null":
        return view.nullable or view.kind in {"null", "any"}
    if view.kind == "any":
        return True
    if view.kind == "union":
        if kind == "object":
            return any(
                matches(ts, alt) for alt in view.alternatives if alt.kind == "object"
            ) or any(matches(ts, alt) for alt in view.alternatives)
        return any(matches(ts, alt) for alt in view.alternatives)
    if kind == "literal":
        return _literal_matches(ts.get("value"), view)
    if kind == "string":
        return view.kind == "string"
    if kind == "number":
        return view.kind == "number"
    if kind == "boolean":
        return view.kind == "boolean"
    if kind == "array":
        return view.kind == "array" and matches(ts.get("items") or {}, view.items or TypeView())
    if kind == "object":
        return view.kind == "object" and _object_matches(ts, view)
    if kind == "map":
        # Record<string, unknown> 是“任意对象”的 TypeScript 表达，可承载任何后端对象。
        if view.kind == "object":
            return True
        if view.kind == "union":
            return any(alt.kind == "object" for alt in view.alternatives)
        return view.kind == "any"
    return True


def _object_matches(ts: dict[str, Any], view: TypeView) -> bool:
    props = ts.get("props") if isinstance(ts.get("props"), dict) else {}
    for name, meta in props.items():
        if name not in view.props:
            if not view.allows_extra:
                return False
            continue
        if not matches(meta.get("type") or {}, view.props[name]):
            return False
    return True


def _check_literal(value: Any, view: TypeView, path: str, errors: list[str]) -> bool:
    if not _literal_matches(value, view):
        if view.enum is not None:
            errors.append(f"{path}: 枚举值 {value!r} 不在后端枚举 {view.enum!r} 中")
        else:
            errors.append(f"{path}: 字面量 {value!r} 与后端类型 {view.kind} 不兼容")
        return False
    return True


def check_shape(
    ts: dict[str, Any],
    view: TypeView,
    *,
    path: str = "$",
    request: bool = False,
    errors: list[str] | None = None,
    depth: int = 0,
) -> list[str]:
    errors = errors if errors is not None else []
    if depth > 24:
        return errors
    kind = str(ts.get("kind") or "unknown")
    if kind in {"any", "unknown", "never", "cyclic", "other"}:
        return errors

    if kind == "union":
        if _ts_nullable(ts) and not view.nullable and view.kind not in {"null", "any"}:
            errors.append(f"{path}: 前端允许 null，后端不允许")
        if not request and not _ts_nullable(ts) and view.nullable:
            errors.append(f"{path}: 后端可空，但前端类型不允许 null")
        non_null = _ts_non_null(ts)
        if non_null and all(member.get("kind") == "literal" for member in non_null):
            if view.kind == "union" and view.enum is None:
                if not all(matches(member, view) for member in non_null):
                    errors.append(f"{path}: 前端枚举值与后端联合类型不兼容")
                return errors
            if view.enum is not None:
                for member in non_null:
                    value = member.get("value")
                    if value not in view.enum:
                        errors.append(f"{path}: 枚举值 {value!r} 不在后端枚举 {view.enum!r} 中")
                return errors
        if request:
            # 请求体是后端契约的子集：每个可能发送的分支都必须被后端接受。
            for member in non_null:
                if not matches(member, view):
                    errors.append(f"{path}: 前端联合类型与后端 {view.kind} 不兼容")
                    break
        else:
            # 响应端允许前端更防御（例如多接一个历史结构），但至少有一个分支
            # 能准确承接当前后端返回，且 null 必须是显式可接受的。
            if not any(matches(member, view) for member in non_null):
                errors.append(f"{path}: 前端联合类型与后端 {view.kind} 不兼容")
        return errors

    if kind == "null":
        if not (view.nullable or view.kind in {"null", "any"}):
            errors.append(f"{path}: 前端允许 null，后端不允许")
        return errors

    if view.kind == "any":
        return errors

    if view.kind == "union":
        if kind == "object":
            object_alts = [alt for alt in view.alternatives if alt.kind == "object"]
            if any(_object_matches(ts, alt) for alt in object_alts):
                return errors
            # 逐个对象候选报告更具体的字段差异。
            if object_alts:
                alt_errors: list[list[str]] = []
                for alt in object_alts:
                    bucket: list[str] = []
                    _check_object(ts, alt, path, request, bucket, depth + 1)
                    alt_errors.append(bucket)
                best = min(alt_errors, key=len)
                errors.extend(best or [f"{path}: 与后端联合对象结构不兼容"])
                return errors
        if not matches(ts, view):
            errors.append(f"{path}: 前端类型与后端联合类型不兼容")
        return errors

    if kind == "literal":
        _check_literal(ts.get("value"), view, path, errors)
        return errors
    if kind == "string":
        if view.kind != "string":
            errors.append(f"{path}: 前端 string 与后端 {view.kind} 不匹配")
        return errors
    if kind == "number":
        if view.kind != "number":
            errors.append(f"{path}: 前端 number 与后端 {view.kind} 不匹配")
        return errors
    if kind == "boolean":
        if view.kind != "boolean":
            errors.append(f"{path}: 前端 boolean 与后端 {view.kind} 不匹配")
        return errors
    if kind == "array":
        if view.kind != "array":
            errors.append(f"{path}: 前端数组与后端 {view.kind} 不匹配")
        elif view.items is not None:
            check_shape(
                ts.get("items") or {},
                view.items,
                path=f"{path}[]",
                request=request,
                errors=errors,
                depth=depth + 1,
            )
        return errors
    if kind == "object":
        if view.kind != "object":
            errors.append(f"{path}: 前端对象与后端 {view.kind} 不匹配")
            return errors
        _check_object(ts, view, path, request, errors, depth)
        return errors
    if kind == "map":
        if view.kind not in {"object", "any"}:
            errors.append(f"{path}: 前端字典与后端 {view.kind} 不匹配")
        elif view.kind == "object" and not view.allows_extra and view.props and request:
            errors.append(f"{path}: 前端自由字典无法满足后端固定请求字段")
        return errors
    return errors


def _check_object(
    ts: dict[str, Any],
    view: TypeView,
    path: str,
    request: bool,
    errors: list[str],
    depth: int,
) -> None:
    props = ts.get("props") if isinstance(ts.get("props"), dict) else {}
    for name, meta in props.items():
        prop_path = f"{path}.{name}"
        if name not in view.props:
            if not view.allows_extra and (request or not meta.get("optional")):
                errors.append(f"{prop_path}: 后端 schema 不存在该字段")
            continue
        backend = view.props[name]
        if (
            not request
            and not meta.get("optional")
            and backend.nullable
            and not _ts_nullable(meta.get("type") or {})
        ):
            errors.append(f"{prop_path}: 后端可空，但前端类型不允许 null")
        check_shape(
            meta.get("type") or {},
            backend,
            path=prop_path,
            request=request,
            errors=errors,
            depth=depth + 1,
        )
    if request:
        for name in sorted(view.required - set(props)):
            errors.append(f"{path}.{name}: 请求体缺少后端必填字段")


def response_schema(spec: dict[str, Any], operation: dict[str, Any]) -> dict[str, Any] | None:
    responses = operation.get("responses") or {}
    for status in ("200", "201", "202"):
        response = responses.get(status)
        if not isinstance(response, dict):
            continue
        schema = response.get("content", {}).get("application/json", {}).get("schema")
        if isinstance(schema, dict):
            return schema
    return None


def request_schema(operation: dict[str, Any]) -> dict[str, Any] | None:
    schema = (
        operation.get("requestBody", {})
        .get("content", {})
        .get("application/json", {})
        .get("schema")
    )
    return schema if isinstance(schema, dict) else None


__all__ = [
    "TypeView",
    "build_view",
    "check_shape",
    "matches",
    "request_schema",
    "response_schema",
]
