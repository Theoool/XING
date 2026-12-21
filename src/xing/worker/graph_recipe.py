"""recipe 图的 worker handler 与配方适配器（C3）。

图（``graphs/recipe.py``）是一个**通用模板**：15 个 recipe key 不各写一份图，
由 ``recipes`` / ``recipe_versions`` 里的定义驱动（steps / 输出 schema / 提示词 /
工具白名单 / 预算）。这里把叶子接回旧实现：

- ``resolve``：``recipes.runtime.resolve_recipe`` + 输入校验 + 建 ``recipe_runs`` 行
- ``build_prompt``：``recipes.runtime._build_prompt``（RECIPE/INSTRUCTION/INPUT/
  PREVIOUS_STEP_OUTPUT/OUTPUT_SCHEMA 的拼法逐字不变）
- ``run_tool``：``recipes.tool_gateway.call_tool``（白名单 + 审计）
- ``validate_and_finish``：``recipes.schema.validate`` + 收尾 ``recipe_runs``

模型调用本身在图的 ``step`` 节点里（走 ``structured``，三级降级 + 重试一次），
所以账本、output_mode、prompt 版本都记在 ``llm_calls`` 上。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from uuid import UUID

from xing.core.errors import NonRetryableError
from xing.graphs.recipe import AGENT_NAME, RECIPE_GRAPH
from xing.graphs.runtime import invoke_graph
from xing.graphs.state import current_context
from xing.recipes import runtime as legacy
from xing.recipes import schema as recipe_schema
from xing.recipes.tool_gateway import call_tool
from xing.worker.context import TaskContext
from xing.worker.handlers import graph_handler


class RecipeGraphService:
    """:class:`xing.graphs.recipe.RecipeService` 的实现。"""

    def __init__(self, task: TaskContext) -> None:
        self._task = task
        self._recipe: Any = None
        self._input: dict[str, Any] = {}
        self._run_id: UUID | None = None
        self._recipe_run_id: UUID | None = None

    async def resolve(self, payload: Mapping[str, object]) -> dict[str, object]:
        data = dict(payload or {})
        key = str(data.get("recipe_key") or "").strip()
        if not key:
            raise NonRetryableError("run_recipe 缺少 recipe_key", code="RECIPE_KEY_MISSING")
        input_data = data.get("input")
        if not isinstance(input_data, dict):
            input_data = {}
        recipe = await legacy.resolve_recipe(
            workspace_id=self._task.workspace_id,
            key=key,
            version=data.get("version"),  # type: ignore[arg-type]
        )
        try:
            recipe_schema.validate(input_data, recipe.input_schema)
        except recipe_schema.SchemaError as exc:
            raise legacy.RecipeInputInvalid(str(exc)) from exc
        run_id = current_context().run_id
        recipe_run_id = await legacy._start_recipe_run(
            workspace_id=self._task.workspace_id,
            run_id=run_id,
            task_id=self._task.id,
            recipe=recipe,
            input_data=input_data,
        )
        self._recipe, self._input = recipe, input_data
        self._run_id, self._recipe_run_id = run_id, recipe_run_id
        steps = list(recipe.definition.get("steps") or [{"type": "model", "purpose": "GENERATE"}])
        return {
            "recipe_key": recipe.key,
            "version": recipe.version,
            "output_schema": dict(recipe.output_schema),
            "steps": [dict(item or {}) for item in steps],
        }

    async def build_prompt(
        self, step: Mapping[str, object], previous: Mapping[str, object] | None
    ) -> dict[str, object]:
        recipe = self._recipe
        system, prompt = legacy._build_prompt(
            recipe, input_data=self._input, previous=dict(previous) if previous else None
        )
        purpose = str(
            (step or {}).get("purpose") or recipe.model_policy.get("purpose") or "generate"
        ).lower()
        temperature = recipe.model_policy.get("temperature")
        max_tokens = recipe.budget.get("max_output_tokens")
        return {
            "system": system,
            "prompt": prompt,
            "purpose": purpose,
            "temperature": float(temperature) if temperature is not None else None,
            "max_output_tokens": int(max_tokens) if max_tokens is not None else None,
        }

    async def run_tool(
        self, step: Mapping[str, object], previous: Mapping[str, object] | None
    ) -> dict[str, object]:
        recipe = self._recipe
        tool_key = str((step or {}).get("tool") or "")
        raw_payload = (step or {}).get("input")
        if raw_payload is None:
            payload: Any = dict(previous) if previous else self._input
        else:
            payload = legacy._resolve_refs(raw_payload, self._input)
        if not isinstance(payload, dict):
            raise legacy.RecipeInputInvalid("Tool 步骤的 input 必须是对象")
        assert self._run_id is not None and self._recipe_run_id is not None
        return await call_tool(
            workspace_id=self._task.workspace_id,
            run_id=self._run_id,
            recipe_run_id=self._recipe_run_id,
            tool_key=tool_key,
            payload=payload,
            allowlist=recipe.tool_allowlist,
            version=_int_or_none((step or {}).get("version")),
        )

    async def validate_and_finish(self, output: Mapping[str, object]) -> dict[str, object]:
        recipe = self._recipe
        assert self._run_id is not None and self._recipe_run_id is not None
        result = dict(output)
        try:
            recipe_schema.validate(result, recipe.output_schema)
        except recipe_schema.SchemaError as exc:
            await legacy._finish_recipe_run(
                self._recipe_run_id,
                status="FAILED",
                error={"code": "RECIPE_OUTPUT_INVALID", "message": str(exc)[:2000]},
                step_count=int(self._steps_ran or 0),
                cost=await legacy._run_cost(self._run_id),
            )
            raise legacy.RecipeOutputInvalid(str(exc)) from exc
        cost = await legacy._run_cost(self._run_id)
        await legacy._finish_recipe_run(
            self._recipe_run_id,
            status="SUCCEEDED",
            output=result,
            step_count=int(self._steps_ran or 0),
            cost=cost,
        )
        return {
            "recipe_run_id": str(self._recipe_run_id),
            "agent_run_id": str(self._run_id),
            "output": result,
            "cost": str(cost),
        }

    #: 实际跑了多少步（由 handler 在结束时写回；用于 recipe_runs.step_count）
    _steps_ran: int | None = None


@dataclass(frozen=True, slots=True)
class _RunnerTask:
    """recipe 入口 handler 没有 TaskContext 形态的入参时用的最小任务描述（满足 GraphTask）。"""

    id: UUID | None
    workspace_id: UUID
    task_type: str
    created_by: UUID | None
    attempt: int


async def run_recipe_via_graph(
    *,
    workspace_id: UUID,
    recipe_key: str,
    input_data: dict[str, Any],
    task_id: UUID | None = None,
    version: int | None = None,
    goal: str | None = None,
    attempt: int = 1,
    task_type: str = "run_recipe",
    created_by: UUID | None = None,
) -> Any:
    """给 ``recipes.runtime.run_recipe`` 的图路由：返回与旧路径同形的 RecipeRunResult。"""
    from xing.recipes.runtime import RecipeRunResult

    task = _RunnerTask(
        id=task_id,
        workspace_id=workspace_id,
        task_type=task_type,
        created_by=created_by,
        attempt=attempt,
    )
    service = RecipeGraphService(task)  # type: ignore[arg-type]
    out = await invoke_graph(
        RECIPE_GRAPH,
        task,  # type: ignore[arg-type]
        agent_name=AGENT_NAME,
        input={"recipe_key": recipe_key, "version": version, "input": dict(input_data or {})},
        goal=(goal or recipe_key)[:2000],
        max_steps=8,
        max_cost=Decimal("1.0"),
        service=service,
    )
    result = dict(out.get("result") or {})
    return RecipeRunResult(
        id=UUID(str(result.get("recipe_run_id"))),
        run_id=UUID(str(result.get("agent_run_id"))),
        output=dict(result.get("output") or {}),
        cost=Decimal(str(result.get("cost") or "0")),
        step_count=int(out.get("cursor") or 0),
    )


@graph_handler("run_recipe")
async def run_recipe_task(task: TaskContext) -> dict[str, Any]:
    """``agent_backend={"run_recipe": "langgraph"}`` 时走的图路径（15 个 recipe key 通用）。"""
    service = RecipeGraphService(task)
    out = await invoke_graph(
        RECIPE_GRAPH,
        task,
        agent_name=AGENT_NAME,
        input={
            "recipe_key": str(task.input.get("recipe_key") or ""),
            "version": task.input.get("version"),
            "input": task.input.get("input") if isinstance(task.input.get("input"), dict) else {},
        },
        goal=str(task.input.get("goal") or task.input.get("recipe_key") or "run_recipe")[:2000],
        max_steps=int(task.input.get("max_steps") or 8),
        max_cost=_budget(task),
        service=service,
    )
    return dict(out.get("result") or {})


def _int_or_none(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _budget(task: TaskContext) -> Decimal:
    raw = task.input.get("max_cost")
    try:
        return Decimal(str(raw)) if raw is not None else Decimal("1.0")
    except ArithmeticError:
        return Decimal("1.0")


__all__ = ["RecipeGraphService", "run_recipe_task"]
