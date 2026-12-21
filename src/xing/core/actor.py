"""当前模型调用属于哪个用户 / 工作区。

ContextVar 的价值在于：Agent 的嵌套调用不需要把 ``user_id`` 一层层透传。
API 请求由认证依赖设置，worker 由任务上下文设置，子任务在同一个上下文里
自然继承。
"""

from __future__ import annotations

from contextvars import ContextVar, Token
from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True, slots=True)
class ModelActor:
    user_id: UUID | None = None
    workspace_id: UUID | None = None


_current: ContextVar[ModelActor | None] = ContextVar("xing_model_actor", default=None)


def set_model_actor(*, user_id: UUID | None, workspace_id: UUID | None = None) -> Token:
    return _current.set(ModelActor(user_id=user_id, workspace_id=workspace_id))


def get_model_actor() -> ModelActor | None:
    return _current.get()


def reset_model_actor(token: Token) -> None:
    _current.reset(token)


__all__ = ["ModelActor", "get_model_actor", "reset_model_actor", "set_model_actor"]
