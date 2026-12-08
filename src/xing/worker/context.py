"""handler 的入参。

为什么不用 ORM 的 ``Task`` 对象，也不用 ``AsyncSession``：

- **不给 session**，handler 就无法写 ``tasks``，也就会被迫在自己的短事务里
  完成业务写入。这不是风格问题 —— 如果 handler 拿着 runner 的 session，
  一次 30 秒的 LLM 调用会让那个事务一直开着，同时造成三件事：租约回收的
  UPDATE 被行锁挡住、连接池被长事务占满、``SKIP LOCKED`` 的并发优势归零。
- **不给 ORM 对象**，handler 就不会顺手改 ``status`` 然后 commit。
  「Worker 是 tasks 状态的唯一写入者」这条规则，靠代码结构保证比靠纪律可靠。

代价是 handler 需要自己开 session 写业务数据，多两行。这个代价换的是
「Agent 不可能越权改任务状态」的结构性保证。
"""

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from xing.models.task import Task


@dataclass(frozen=True, slots=True)
class TaskContext:
    """handler 能看到的全部任务信息。都是值，不是引用。"""

    id: UUID
    workspace_id: UUID
    task_type: str
    input: dict[str, Any]
    retry_count: int
    max_retries: int
    #: 瞬时错误宽限次数。宽限重试不消耗 ``retry_count``，但**仍然是新的一次
    #: 执行** —— 不计入 attempt 会让 ``agent_runs(task_id, attempt)`` 撞唯一键。
    grace_attempts: int = 0
    #: 前置任务 id。handler 用它去找上游输出（``agents.upstream``）。
    #: 顺序由数据库返回顺序决定 —— 依赖是集合，不是序列，任何顺序假设都是错的。
    depends_on: tuple[UUID, ...] = ()
    #: 排产优先级。派发者（如 orchestrator）把它透传给子任务，
    #: 让「用户标了急的目标」整条链都排在前面，而不是只有第一步快。
    priority: int = 0
    #: 任务发起人。后台 Agent 读用户数据时用它绑定 RLS。
    created_by: UUID | None = None

    @classmethod
    def from_task(cls, task: Task) -> "TaskContext":
        return cls(
            id=task.id,
            workspace_id=task.workspace_id,
            task_type=task.task_type,
            created_by=task.created_by,
            input=dict(task.input or {}),
            retry_count=task.retry_count,
            max_retries=task.max_retries,
            grace_attempts=int((task.error or {}).get("grace_attempts") or 0),
            depends_on=tuple(task.depends_on or ()),
            priority=task.priority,
        )

    @property
    def attempt(self) -> int:
        """本次是第几次执行（1 起）。直接对应 ``agent_runs.attempt``。

        宽限重试也是新执行：``retry_count`` 不变，但 ``grace_attempts`` 会 +1。
        只用 ``retry_count + 1`` 会让第二次宽限执行与第一次共用同一个
        ``(task_id, attempt)``，在 ``start_run`` 插入 agent_runs 时直接撞唯一键。
        """
        return self.retry_count + self.grace_attempts + 1
