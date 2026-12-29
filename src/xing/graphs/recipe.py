"""recipe：通用配方图模板（task_type=run_recipe，C3）。

一条 Recipe 的定义（步骤 / 输入输出 schema / 提示词 / 工具白名单 / 预算）来自
``recipes`` + ``recipe_versions`` 两张表；运行时把它画成一张小图：

```
START → resolve → step ─(还有下一步)──→ step   （自环，cursor 封顶）
                        └(步骤跑完)────→ validate → END
```

- ``step`` 节点按 ``definition.steps`` 逐个执行：``model`` 步用
  :func:`structured`（契约由 ``output_schema`` 动态生成的 Pydantic 模型给出，
  三级降级 + 重试一次是框架的事，不再手写 JSON 解析/补引号）；``tool`` 步走
  ``recipes.tool_gateway.call_tool``（白名单 + 审计）。
- ``validate`` 步骤按 ``output_schema`` 校验最终输出，并把 ``recipe_runs`` 收尾。

15 个 key（article.brief/draft、style.humanize、variant.*、ip.*、viral.*、
voice.profile、recipe.echo）走同一张图，**不用为每个 key 写一份代码** ——
「一个模板 + 版本化定义」就是 Recipe 层存在的意义。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, Protocol, TypedDict, cast

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from pydantic import BaseModel, ConfigDict, Field, create_model

from xing.core.errors import NonRetryableError
from xing.graphs.state import GraphContext
from xing.llm.structured import structured
from xing.models.runtime import LlmPurpose

AGENT_NAME = "recipe"

_SCALARS: dict[str, Any] = {"string": str, "integer": int, "number": float, "boolean": bool}


class RecipeService(Protocol):
    """图与「解析配方 / 跑工具 / 落 recipe_run」之间的唯一接口。"""

    async def resolve(self, payload: Mapping[str, object]) -> dict[str, object]: ...
    async def run_tool(
        self, step: Mapping[str, object], previous: Mapping[str, object] | None
    ) -> dict[str, object]: ...
    async def build_prompt(
        self, step: Mapping[str, object], previous: Mapping[str, object] | None
    ) -> dict[str, object]: ...
    async def note_step(self) -> None: ...
    async def validate_and_finish(self, output: Mapping[str, object]) -> dict[str, object]: ...


class RecipeState(TypedDict, total=False):
    input: dict[str, object]
    recipe_key: str
    version: int | None
    output_schema: dict[str, object]
    steps: list[dict[str, object]]
    cursor: int
    last_output: dict[str, object]
    result: dict[str, object]


def _kind_type(prop: dict[str, Any], kind: Any) -> Any:
    if kind == "array":
        items = prop.get("items")
        item_type = _field_type(items) if isinstance(items, dict) else Any
        return list[item_type]  # type: ignore[valid-type]
    if kind == "object":
        if "properties" in prop:
            return model_from_schema("Nested", prop)
        return dict[str, Any]
    return _SCALARS.get(str(kind), Any)


def _field_type(prop: Any) -> Any:
    """JSON Schema 片段 → Python 类型（只覆盖 Recipe 定义里实际用到的构造）。

    ``type`` 可以是列表（如 ``["string", "null"]``）：不能只拿 ``str(kind)``
    去查标量表，否则会退化成 ``Any``——结构化输出契约里该字段就只剩 ``{}``，
    模型可以随便塞对象，最后由 ``recipes.schema.validate`` 在收尾时炸掉。
    这里把每个分支转成联合类型，可空字段在 schema 里就是真正的 ``string|null``。
    """
    if not isinstance(prop, dict):
        return Any
    enum = prop.get("enum")
    if isinstance(enum, list) and enum:
        return Literal[tuple(enum)]  # type: ignore[misc]
    kind = prop.get("type")
    kinds: list[Any] = list(kind) if isinstance(kind, list) else [kind]
    branches: list[Any] = []
    for item in kinds:
        branches.append(type(None) if item == "null" else _kind_type(prop, item))
    if not branches:
        return Any
    result = branches[0]
    for branch in branches[1:]:
        result = result | branch
    return result


def model_from_schema(name: str, schema: Mapping[str, Any]) -> type[BaseModel]:
    """把配方声明的 ``output_schema`` 变成 Pydantic 模型（形状只定义一次）。"""
    props = schema.get("properties") or {}
    required = set(schema.get("required") or ())
    fields: dict[str, Any] = {}
    for key, prop in props.items():
        prop_dict = prop if isinstance(prop, dict) else {}
        annotation = _field_type(prop_dict)
        kwargs: dict[str, Any] = {"description": prop_dict.get("description")}
        kind = prop_dict.get("type")
        kinds = set(kind) if isinstance(kind, list) else {kind}
        if "string" in kinds:
            if isinstance(prop_dict.get("minLength"), int):
                kwargs["min_length"] = prop_dict["minLength"]
            if isinstance(prop_dict.get("maxLength"), int):
                kwargs["max_length"] = prop_dict["maxLength"]
        if "array" in kinds:
            if isinstance(prop_dict.get("minItems"), int):
                kwargs["min_length"] = prop_dict["minItems"]
            if isinstance(prop_dict.get("maxItems"), int):
                kwargs["max_length"] = prop_dict["maxItems"]
        if key in required:
            fields[key] = (annotation, Field(..., **kwargs))
        else:
            fields[key] = (annotation | None, Field(None, **kwargs))
    config = (
        ConfigDict(extra="forbid") if schema.get("additionalProperties") is False else ConfigDict()
    )
    model = create_model(name, __config__=config, **fields)
    return cast(type[BaseModel], model)


def _service(runtime: Runtime[GraphContext]) -> Any:
    service = runtime.context.service
    if service is None:
        raise NonRetryableError("recipe 图缺少 service 适配器", code="MISSING_SERVICE")
    return service


# ---------------------------------------------------------------- 节点


async def resolve(state: RecipeState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    """解析配方（key + version）并校验输入。"""
    out = await _service(runtime).resolve(dict(state))
    return {**out, "cursor": 0, "last_output": {}}


async def step(state: RecipeState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    """执行 ``steps[cursor]``：``model`` 步走 structured，``tool`` 步走工具网关。"""
    service = _service(runtime)
    steps = list(state.get("steps") or [])
    cursor = int(state.get("cursor") or 0)
    current = dict(steps[cursor] or {})
    kind = str(current.get("type") or "model")
    previous = dict(state.get("last_output") or {}) or None
    if kind == "tool":
        out = await service.run_tool(current, previous)
        await service.note_step()
        return {"last_output": dict(out), "cursor": cursor + 1}

    options = await service.build_prompt(current, previous)
    schema = dict(state.get("output_schema") or {})
    model = model_from_schema("RecipeOutput", schema)
    purpose = str(current.get("purpose") or options.get("purpose") or LlmPurpose.GENERATE).lower()
    chat = runtime.context.model(
        purpose,
        temperature=options.get("temperature"),
        max_output_tokens=options.get("max_output_tokens"),
    )
    llm = structured(chat, model)
    messages = [
        SystemMessage(content=str(options.get("system") or "")),
        HumanMessage(content=str(options.get("prompt") or "")),
    ]
    parsed = await llm.ainvoke(messages)
    await service.note_step()
    # 可选字段没出现在 tool-call args 里时不要补 None：配方 schema 可能不允许 null，
    # 而 ``exclude_unset`` 保留模型显式返回的 null。
    return {
        "last_output": parsed.model_dump(mode="json", exclude_unset=True),
        "cursor": cursor + 1,
    }


async def validate(state: RecipeState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    """按 ``output_schema`` 校验最终输出并收尾 recipe_run。"""
    out = await _service(runtime).validate_and_finish(dict(state.get("last_output") or {}))
    return {"result": out}


def route_after_step(state: RecipeState) -> str:
    """还有步骤就继续，跑完就去校验。cursor 只增不减 → 循环一定停。"""
    steps = list(state.get("steps") or [])
    return "step" if int(state.get("cursor") or 0) < len(steps) else "validate"


def build() -> CompiledStateGraph[RecipeState, GraphContext, RecipeState, RecipeState]:
    graph: StateGraph[RecipeState, GraphContext, RecipeState, RecipeState] = StateGraph(
        RecipeState, context_schema=GraphContext
    )
    graph.add_node("resolve", resolve)
    graph.add_node("step", step)
    graph.add_node("validate", validate)
    graph.add_edge(START, "resolve")
    graph.add_edge("resolve", "step")
    graph.add_conditional_edges("step", route_after_step, {"step": "step", "validate": "validate"})
    graph.add_edge("validate", END)
    return graph.compile()


RECIPE_GRAPH = build()

__all__ = [
    "AGENT_NAME",
    "RECIPE_GRAPH",
    "RecipeState",
    "build",
    "model_from_schema",
    "route_after_step",
]
