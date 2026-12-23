"""Agent 输出 UI block 契约（v0）。

agent 不写 HTML/JS：后端把工具的结构化结果**确定性**地映射成少量白名单 block（JSON），
桌面端用 ``@json-render/vue`` 的 catalog 渲染（见 docs/architecture/AGENT_GENERATIVE_UI.md）。
``answer`` 文本永远是第一公民：块只是证据 / 动作区，丢了、坏了也能读。

线上形状（SSE ``{"type":"ui","block":…}`` 与 ``message.metadata.blocks[]`` 同形）::

    {"id": "asset_list_1a2b3c4d5e", "kind": "asset_list", "v": 1, "props": {...}}

- ``id``：同一条消息内稳定 —— 同一个结果重发 = 覆盖（不重复）
- ``kind``：白名单之一（P0：sources / asset_list / task_list / approval_card）
- ``v``：schema 版本，目前只有 1
- ``props``：每个 kind 一个子模型，``extra="forbid"``（多一个字段就整块拒收）

块是**只读派生**：重放同一 run 得到同一组块；唯一可变的是 ``approval_card.props.state``。
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

#: 单条消息最多带几块（超出的丢弃，文本不受影响）。
MAX_BLOCKS_PER_MESSAGE = 6
#: 单块序列化后的字符上限（超了先砍条目，实在放不下就整块不发）。
MAX_BLOCK_CHARS = 2000
#: 列表类块单次最多几条（与 citations 的 12 条同口径）。
MAX_BLOCK_ITEMS = 12


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SourceItem(_Strict):
    """``sources`` 的一行：回答引用的证据。"""

    type: str = Field(max_length=32)
    id: str = Field(max_length=80)
    n: int | None = Field(default=None, ge=1, le=99)
    title: str | None = Field(default=None, max_length=160)
    label: str | None = Field(default=None, max_length=80)
    snippet: str | None = Field(default=None, max_length=200)


class SourcesProps(_Strict):
    items: list[SourceItem] = Field(default_factory=list, max_length=MAX_BLOCK_ITEMS)
    truncated: bool = False


class AssetItem(_Strict):
    """``asset_list`` 的一行：内容 / 知识命中。"""

    id: str = Field(max_length=80)
    title: str = Field(max_length=160)
    snippet: str | None = Field(default=None, max_length=220)
    kind: str | None = Field(default=None, max_length=32)
    score: float | None = None


class AssetListProps(_Strict):
    items: list[AssetItem] = Field(default_factory=list, max_length=MAX_BLOCK_ITEMS)
    total: int | None = Field(default=None, ge=0)
    truncated: bool = False


class TaskItem(_Strict):
    """``task_list`` 的一行。"""

    id: str = Field(max_length=80)
    task_type: str = Field(max_length=64)
    status: str = Field(max_length=32)
    created_at: str | None = Field(default=None, max_length=40)


class TaskListProps(_Strict):
    items: list[TaskItem] = Field(default_factory=list, max_length=MAX_BLOCK_ITEMS)
    truncated: bool = False


class ApprovalCall(_Strict):
    """一条待裁决的写工具调用。"""

    tool: str = Field(max_length=64)
    args: dict[str, Any] = Field(default_factory=dict)
    summary: str | None = Field(default=None, max_length=160)


class ApprovalCardProps(_Strict):
    run_id: str = Field(max_length=64)
    question: str = Field(max_length=200)
    calls: list[ApprovalCall] = Field(default_factory=list, max_length=4)
    state: Literal["pending", "approved", "rejected"] = "pending"


class _BlockBase(_Strict):
    id: str = Field(min_length=1, max_length=48)
    v: Literal[1] = 1
    title: str | None = Field(default=None, max_length=120)


class SourcesBlock(_BlockBase):
    kind: Literal["sources"] = "sources"
    props: SourcesProps


class AssetListBlock(_BlockBase):
    kind: Literal["asset_list"] = "asset_list"
    props: AssetListProps


class TaskListBlock(_BlockBase):
    kind: Literal["task_list"] = "task_list"
    props: TaskListProps


class ApprovalCardBlock(_BlockBase):
    kind: Literal["approval_card"] = "approval_card"
    props: ApprovalCardProps


#: 白名单联合（按 ``kind`` 判别）。
UIBlock = Annotated[
    SourcesBlock | AssetListBlock | TaskListBlock | ApprovalCardBlock,
    Field(discriminator="kind"),
]

_BLOCK_ADAPTER: TypeAdapter[UIBlock] = TypeAdapter(UIBlock)


def validate_block(raw: Any) -> dict[str, Any] | None:
    """白名单校验：过了返回规范化的 dict（JSON 友好），不过返回 ``None``（调用方丢弃，不抛）。"""
    try:
        block = _BLOCK_ADAPTER.validate_python(raw)
    except ValidationError:
        return None
    return block.model_dump(mode="json")


__all__ = [
    "MAX_BLOCKS_PER_MESSAGE",
    "MAX_BLOCK_CHARS",
    "MAX_BLOCK_ITEMS",
    "ApprovalCall",
    "ApprovalCardBlock",
    "ApprovalCardProps",
    "AssetItem",
    "AssetListBlock",
    "AssetListProps",
    "SourceItem",
    "SourcesBlock",
    "SourcesProps",
    "TaskItem",
    "TaskListBlock",
    "TaskListProps",
    "UIBlock",
    "validate_block",
]
