"""Worker task adapter for running one versioned Skill."""

from __future__ import annotations

from typing import Any

from xing.skills.runtime import run_skill
from xing.worker.context import TaskContext
from xing.worker.handlers import handler


@handler("run_skill")
async def run_skill_task(task: TaskContext) -> dict[str, Any]:
    skill_key = str(task.input.get("skill_key", "")).strip()
    if not skill_key:
        raise ValueError("run_skill 缺少 skill_key")
    input_data = task.input.get("input", {})
    if not isinstance(input_data, dict):
        raise ValueError("run_skill.input 必须是对象")
    result = await run_skill(
        workspace_id=task.workspace_id,
        skill_key=skill_key,
        input_data=input_data,
        task_id=task.id,
        version=task.input.get("version"),
        goal=task.input.get("goal"),
        attempt=task.attempt,
    )
    return {
        "skill_run_id": str(result.id),
        "agent_run_id": str(result.run_id),
        "output": result.output,
        "cost": str(result.cost),
        "step_count": result.step_count,
    }
