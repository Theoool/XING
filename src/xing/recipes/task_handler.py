"""Worker task adapter for running one versioned Recipe."""

from __future__ import annotations

from typing import Any

from xing.recipes.runtime import run_recipe
from xing.worker.context import TaskContext
from xing.worker.handlers import handler


@handler("run_recipe")
async def run_recipe_task(task: TaskContext) -> dict[str, Any]:
    recipe_key = str(task.input.get("recipe_key", "")).strip()
    if not recipe_key:
        raise ValueError("run_recipe 缺少 recipe_key")
    input_data = task.input.get("input", {})
    if not isinstance(input_data, dict):
        raise ValueError("run_recipe.input 必须是对象")
    result = await run_recipe(
        workspace_id=task.workspace_id,
        task_type=task.task_type,
        created_by=task.created_by,
        recipe_key=recipe_key,
        input_data=input_data,
        task_id=task.id,
        version=task.input.get("version"),
        goal=task.input.get("goal"),
        attempt=task.attempt,
    )
    return {
        "recipe_run_id": str(result.id),
        "agent_run_id": str(result.run_id),
        "output": result.output,
        "cost": str(result.cost),
        "step_count": result.step_count,
    }
