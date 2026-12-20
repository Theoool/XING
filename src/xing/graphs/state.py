"""图上下文：租户、run、模型句柄与数据库会话工厂（规范 §4.1 / §9）。

节点签名是 ``async def node(state, runtime: Runtime[GraphContext])``：``state``
只放本图数据，``runtime.context`` 才是「这次执行属于谁、花谁的钱」。

三条规则靠这个对象落地：

1. **租户边界**：``workspace_id`` / ``user_id`` 来自 ``invoke_graph`` 的开头，
   不是节点自己传的；同一图里所有 DB 访问都在这条 RLS 上下文里。
2. **模型唯一入口**：``context.model(purpose)`` 是本图里唯一能拿到模型句柄的
   地方 —— 它把价格、计费方、prompt 版本一起写进 metadata，账本据此记账。
3. **节点不拿 session**：需要 DB 时用 ``async with context.session() as s``，
   再把 ``s`` 交给 service 层调用。节点自己写 SQL 是违规的（规范 §4.2）。
"""

from __future__ import annotations

from collections.abc import Mapping
from contextvars import ContextVar, Token
from dataclasses import dataclass, replace
from typing import Any, Protocol
from uuid import UUID

from langchain_core.language_models import BaseChatModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from xing.db.worker import WorkerSession
from xing.llm.factory import ChatModel, ModelSpec, chat_model, platform_spec


class PromptRef(Protocol):
    """提示词对象的最小形状：只有 id 与版本会被记账。"""

    @property
    def prompt_id(self) -> str: ...

    @property
    def version(self) -> str: ...


class GraphTask(Protocol):
    """``TaskContext``（worker）与手工触发都必须满足的最小形状。

    用 Protocol 而不是 import ``xing.worker.context``：``graphs`` 不许依赖
    ``worker``（规范 §2 依赖表），而结构类型让 worker 传进来的对象天然满足。
    """

    @property
    def id(self) -> UUID: ...

    @property
    def workspace_id(self) -> UUID: ...

    @property
    def task_type(self) -> str: ...

    @property
    def created_by(self) -> UUID | None: ...

    @property
    def attempt(self) -> int: ...


@dataclass(frozen=True, slots=True)
class GraphContext:
    """一次图执行的上下文。**只放值**：可序列化、不持有 session / ORM 对象。"""

    workspace_id: UUID
    run_id: UUID
    agent_name: str
    user_id: UUID | None = None
    task_id: UUID | None = None
    conversation_id: UUID | None = None
    model_spec: ModelSpec | None = None
    #: 工具桥（规范 §7）。对话图用它拿工具清单与执行；没有就是纯对话。
    tools: Any = None
    session_factory: async_sessionmaker[AsyncSession] = WorkerSession
    #: 多步图的可选服务适配器（例如检索/落库）。单发图不使用它；节点只通过
    #: 这个对象访问 IO，从而保持「节点不直接开会话」的边界。
    service: object | None = None

    def session(self) -> AsyncSession:
        """开一个属于当前租户的会话：``async with context.session() as session:``。"""
        return self.session_factory()

    def model(
        self,
        purpose: str,
        *,
        escalate: int = 0,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
        prompt: PromptRef | None = None,
    ) -> ChatModel:
        """按用途取模型句柄。``escalate=1`` 往上退一档（修复调用用）。"""
        spec = self.model_spec or platform_spec()
        chat = chat_model(
            spec,
            purpose=purpose,
            escalate=escalate,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
        )
        if prompt is not None:
            chat = replace(chat, prompt_id=prompt.prompt_id, prompt_version=prompt.version)
        return chat

    def metadata(self, extra: Mapping[str, object] | None = None) -> dict[str, object]:
        """写进 trace / 账本的租户上下文。值一律字符串或 None（JSON 安全）。"""
        meta: dict[str, object] = {
            "workspace_id": str(self.workspace_id),
            "run_id": str(self.run_id),
            "task_id": str(self.task_id) if self.task_id else None,
            "agent_name": self.agent_name,
        }
        if self.user_id is not None:
            meta["user_id"] = str(self.user_id)
        if extra:
            meta.update(extra)
        return meta


_current: ContextVar[GraphContext | None] = ContextVar("xing_graph_context", default=None)


def current_context() -> GraphContext:
    """当前执行的图上下文。不在 ``invoke_graph`` 里调用就是编程错误，直接抛。"""
    ctx = _current.get()
    if ctx is None:
        raise RuntimeError("当前不在图执行上下文内：请通过 xing.graphs.runtime.invoke_graph 启动")
    return ctx


def set_context(ctx: GraphContext) -> Token[GraphContext | None]:
    return _current.set(ctx)


def reset_context(token: Token[GraphContext | None]) -> None:
    _current.reset(token)


def unwrap_model(chat: ChatModel | BaseChatModel) -> BaseChatModel:
    """给需要原生 ``bind_tools`` 的节点用：拿到模型本体。"""
    return chat.llm if isinstance(chat, ChatModel) else chat


__all__ = [
    "GraphContext",
    "GraphTask",
    "PromptRef",
    "current_context",
    "reset_context",
    "set_context",
    "unwrap_model",
]
