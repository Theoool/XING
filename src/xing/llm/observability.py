"""LangSmith 接线：环境变量与每次调用的 trace config（规范 §13）。

两件事：

1. :func:`configure_langsmith` 把 ``settings`` 里的 LangSmith 配置导出成 SDK 认的
   环境变量。SDK 只读进程环境，pydantic 只读配置对象 —— 不导出这一步，
   ``LANGSMITH_TRACING=true`` 写在 ``.env`` 里也不会生效。
2. :func:`trace_config` 组出每次 ``graph.invoke/astream`` 的 config 片段：
   ``run_name`` / ``tags`` / ``metadata``。规范要求「可观测是默认值」，
   所以这些字段不是可选项，而是由调用处填好参数后自动生成。

隐私默认值（ADR D1）：``LANGSMITH_HIDE_INPUTS`` / ``LANGSMITH_HIDE_OUTPUTS``
默认 true —— trace 里只有元数据与耗时，不把租户正文送到外部服务。
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Iterable, Mapping
from typing import Any
from uuid import UUID

import structlog

from xing.core.config import settings

log = structlog.get_logger(__name__)


def configure_langsmith() -> None:
    """把配置导出成 SDK 读的环境变量。幂等，且不覆盖进程里已经显式设置的变量。"""
    if not settings.langsmith_tracing:
        # 显式写 false：SDK 读不到就会当成关，但写出来能避免「父进程开了 trace」
        # 这种继承场景里悄悄外发。
        os.environ.setdefault("LANGSMITH_TRACING", "false")
        return
    os.environ.setdefault("LANGSMITH_TRACING", "true")
    api_key = settings.langsmith_api_key.get_secret_value()
    if api_key:
        os.environ.setdefault("LANGSMITH_API_KEY", api_key)
    os.environ.setdefault("LANGSMITH_PROJECT", settings.langsmith_project_name)
    if settings.langsmith_endpoint:
        os.environ.setdefault("LANGSMITH_ENDPOINT", settings.langsmith_endpoint)
    os.environ.setdefault(
        "LANGSMITH_HIDE_INPUTS", "true" if settings.langsmith_hide_inputs else "false"
    )
    os.environ.setdefault(
        "LANGSMITH_HIDE_OUTPUTS", "true" if settings.langsmith_hide_outputs else "false"
    )


def tracing_enabled() -> bool:
    """当前进程会不会真的往 LangSmith 发 trace。测试断言用。"""
    return os.environ.get("LANGSMITH_TRACING", "").strip().lower() == "true"


def trace_tags(
    *, agent_name: str, task_type: str | None = None, extra: Iterable[str] = ()
) -> list[str]:
    """规范 §13：``[agent_name, task_type, env]``。"""
    tags = [agent_name]
    if task_type:
        tags.append(task_type)
    tags.append(settings.app_env or "local")
    tags.extend(item for item in extra if item)
    return tags


def trace_metadata(
    *,
    run_id: UUID,
    workspace_id: UUID,
    task_id: UUID | None = None,
    extra: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """规范 §13 的三个必填 metadata：workspace / task / run。值一律字符串（JSON 安全）。"""
    meta: dict[str, object] = {
        "workspace_id": str(workspace_id),
        "run_id": str(run_id),
        "task_id": str(task_id) if task_id else None,
        "agent_backend": "langgraph",
    }
    if extra:
        meta.update(extra)
    return meta


__all__ = [
    "configure_langsmith",
    "feedback_enabled",
    "send_feedback",
    "trace_metadata",
    "trace_tags",
    "tracing_enabled",
]


def feedback_enabled() -> bool:
    """只有显式开启 tracing 且配置了 API Key 时才回写用户反馈。"""
    return bool(settings.langsmith_tracing and settings.langsmith_api_key.get_secret_value())


async def send_feedback(
    langsmith_run_id: str,
    *,
    key: str,
    score: float | None = None,
    comment: str | None = None,
    source_info: Mapping[str, Any] | None = None,
) -> bool:
    """把用户拒绝/改判/选标题等线上反馈写回 LangSmith。

    默认关闭时直接返回 False，绝不引入额外网络依赖。回写失败也只记日志：
    线上业务动作已经完成，不能因为观测后端抖动让用户请求失败。
    """
    if not feedback_enabled() or not langsmith_run_id:
        return False
    try:
        from langsmith import Client

        client = Client(
            api_key=settings.langsmith_api_key.get_secret_value(),
            api_url=settings.langsmith_endpoint or None,
        )
        await asyncio.to_thread(
            client.create_feedback,
            langsmith_run_id,
            key=key,
            score=score,
            comment=comment,
            source_info=dict(source_info or {}),
        )
        return True
    except Exception as exc:  # noqa: BLE001 - 观测失败不能影响业务
        log.warning("langsmith.feedback_failed", run_id=langsmith_run_id, error=str(exc)[:200])
        return False
