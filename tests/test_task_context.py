"""TaskContext 的执行序号契约。"""

from __future__ import annotations

from uuid import uuid4

from xing.models.task import Task
from xing.worker.context import TaskContext


def test_attempt_counts_transient_grace_retries() -> None:
    task = Task(
        id=uuid4(),
        workspace_id=uuid4(),
        task_type="expand_topics",
        input={},
        retry_count=0,
        max_retries=3,
        error={"code": "RATE_LIMIT", "grace_attempts": 2},
        priority=0,
    )
    context = TaskContext.from_task(task)
    # 宽限重试不消耗 retry_count，但它是新执行；attempt 必须跟着走，
    # 否则 agent_runs(task_id, attempt) 会撞唯一键。
    assert context.attempt == 3


def test_attempt_still_increments_with_retry_count() -> None:
    context = TaskContext(
        id=uuid4(),
        workspace_id=uuid4(),
        task_type="expand_topics",
        input={},
        retry_count=2,
        max_retries=3,
        grace_attempts=1,
    )
    assert context.attempt == 4
