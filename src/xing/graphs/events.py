"""流式事件契约：前端 SSE 只认这一种对象（规范 §11）。

之前每个调用点临时拼 dict，字段名靠约定 —— 改一处就漏一处。这里把
「有哪些事件、每种带什么」写成模型：

================  ==============================================
``intent``        决策：要做什么（``name`` = intent 名）
``tool``          发起一次工具调用（``name`` = 工具名，``payload`` = 参数）
``tool_result``   工具返回（``name`` = 工具名，``payload`` = 结果摘要）
``delta``         回答的文本增量（``content``）——**决策步骤不发 delta**
``answer``        完整回答（``content``）
``done``          正常结束（``payload`` = 可选的终态摘要）
``error``         失败（``code`` + ``message``）
``ui``            一张 UI block（``payload`` = ``{"block": {…}}``，白名单见 ``schemas/agent_ui``）
``approval_request`` 图挂在写工具审批闸门（``payload`` = ``{run_id, calls, question}``）
================  ==============================================

``run_id`` 一律是 ``agent_runs.id``：同一轮对话里多次执行靠它区分。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

EventType = Literal[
    "intent",
    "tool",
    "tool_result",
    "delta",
    "answer",
    "done",
    "error",
    "ui",
    "approval_request",
]


class RunEvent(BaseModel):
    """一条流式事件。``type`` 决定哪些字段有意义，其余为 ``None``。"""

    type: EventType = Field(description="事件类型，前端按它分支")
    run_id: str | None = Field(default=None, description="agent_runs.id")
    name: str | None = Field(default=None, description="intent 名或工具名")
    content: str | None = Field(default=None, description="回答文本（delta / answer）")
    payload: dict[str, object] | None = Field(default=None, description="结构化载荷")
    code: str | None = Field(default=None, description="错误码（error）")
    message: str | None = Field(default=None, description="错误说明（error）")

    # ---------------------------------------------------------- 构造器
    @classmethod
    def for_intent(cls, name: str, *, run_id: str | None = None) -> RunEvent:
        return cls(type="intent", name=name, run_id=run_id)

    @classmethod
    def for_tool(
        cls, name: str, args: dict[str, object] | None = None, *, run_id: str | None = None
    ) -> RunEvent:
        return cls(type="tool", name=name, payload=args, run_id=run_id)

    @classmethod
    def for_tool_result(
        cls, name: str, result: dict[str, object] | None = None, *, run_id: str | None = None
    ) -> RunEvent:
        return cls(type="tool_result", name=name, payload=result, run_id=run_id)

    @classmethod
    def for_delta(cls, text: str, *, run_id: str | None = None) -> RunEvent:
        return cls(type="delta", content=text, run_id=run_id)

    @classmethod
    def for_answer(cls, text: str, *, run_id: str | None = None) -> RunEvent:
        return cls(type="answer", content=text, run_id=run_id)

    @classmethod
    def for_done(cls, *, run_id: str | None = None, **summary: object) -> RunEvent:
        return cls(type="done", run_id=run_id, payload=dict(summary) or None)

    @classmethod
    def for_error(cls, code: str, message: str, *, run_id: str | None = None) -> RunEvent:
        return cls(type="error", code=code, message=message, run_id=run_id)

    @classmethod
    def for_ui(cls, block: dict[str, object], *, run_id: str | None = None) -> RunEvent:
        return cls(type="ui", payload={"block": block}, run_id=run_id)

    @classmethod
    def for_approval_request(
        cls, payload: dict[str, object], *, run_id: str | None = None
    ) -> RunEvent:
        return cls(type="approval_request", payload=payload, run_id=run_id)

    def sse(self) -> str:
        """按 SSE 帧格式序列化（``data: <json>\\n\\n``）。"""
        return f"data: {self.model_dump_json(exclude_none=True)}\n\n"


__all__ = ["EventType", "RunEvent"]
