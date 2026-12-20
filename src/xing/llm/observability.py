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

import os
from collections.abc import Iterable, Mapping
from uuid import UUID

from xing.core.config import settings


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


__all__ = ["configure_langsmith", "trace_metadata", "trace_tags", "tracing_enabled"]
