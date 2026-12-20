"""Prompt Hub：版本化提示词的装载器（规范 §6）。

一个提示词模块（``xing/prompts/<agent>.py``）导出三个常量：

    PROMPT_ID = "xing/opinion-check"
    PROMPT_VERSION = "v3"
    PROMPT = build_prompt(PROMPT_ID, PROMPT_VERSION, [("system", "..."), ("human", "...")])

``PROMPT`` 是一个 ``ChatPromptTemplate``（带 ``prompt_id`` / ``version`` 两个字段），
节点直接 ``await PROMPT.ainvoke({...})``；它的 id 与版本会被
``llm/structured`` 记进 ``llm_calls.prompt_id / prompt_version``。

**本地快照是离线真相**：测试、CI、断网都跑它（不产生任何 IO）。
上线版本在 LangSmith Hub，``PROMPT_VERSION`` 必须与 Hub 上的 commit / tag 对齐。
需要「优先用 Hub 上那一版」的调用点显式调 :func:`resolve_prompt` —— 模块导入
期不做 IO，拉不到就落回本地快照并告警，不让网络故障变成服务起不来。
"""

from __future__ import annotations

from collections.abc import Sequence

import structlog
from langchain_core.prompts import ChatPromptTemplate

from xing.core.config import settings

log = structlog.get_logger(__name__)

#: Hub 上「当前上线版本」的标签（规范 §6.3）。
PROD_TAG = "prod"


class VersionedPrompt(ChatPromptTemplate):
    """带身份（``prompt_id`` / ``version``）的 ``ChatPromptTemplate``。

    身份是账本列 ``llm_calls.prompt_id / prompt_version`` 的来源：提示词一旦
    离开模块常量，没有这两个字段就再也答不上「这条输出是哪版提示词产生的」。
    """

    prompt_id: str = ""
    version: str = ""


def build_prompt(
    prompt_id: str, version: str, messages: Sequence[tuple[str, str]]
) -> VersionedPrompt:
    """从 ``[(role, template), ...]`` 建一个版本化提示词。**纯函数，无 IO**。"""
    base = ChatPromptTemplate.from_messages(list(messages))
    return VersionedPrompt(
        messages=base.messages,
        input_variables=list(base.input_variables),
        prompt_id=prompt_id,
        version=version,
    )


def hub_enabled() -> bool:
    """Hub 只在「开了 tracing 且配了 API Key」时可用。测试环境恒为 False。"""
    if not settings.langsmith_tracing:
        return False
    return bool(settings.langsmith_api_key.get_secret_value())


def load_from_hub(prompt_id: str, version: str, *, tag: str = PROD_TAG) -> VersionedPrompt | None:
    """从 LangSmith Hub 拉 ``prompt_id`` 的 ``tag`` 版本。任何失败都返回 None。"""
    if not hub_enabled():
        return None
    try:
        from langsmith import Client

        client = Client()
        template = client.pull_prompt(prompt_id, include_model=False)
    except Exception as exc:  # noqa: BLE001 - 网络/权限/版本缺失都只能落回本地
        log.warning("prompt.hub_unavailable", prompt_id=prompt_id, error=str(exc)[:200])
        return None
    return VersionedPrompt(
        messages=template.messages,
        input_variables=list(template.input_variables),
        prompt_id=prompt_id,
        version=version,
    )


def resolve_prompt(prompt: VersionedPrompt) -> VersionedPrompt:
    """优先 Hub 上的 ``prod`` 版本，拉不到就用传进来的本地快照。"""
    remote = load_from_hub(prompt.prompt_id, prompt.version)
    if remote is not None:
        return remote
    return prompt


__all__ = [
    "PROD_TAG",
    "VersionedPrompt",
    "build_prompt",
    "hub_enabled",
    "load_from_hub",
    "resolve_prompt",
]
