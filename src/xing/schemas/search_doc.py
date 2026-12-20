"""检索材料在图状态里的纯值表示。

``SearchDoc`` 是搜索层的 dataclass；图 state 只放可序列化的模型。两者转换
只发生在 graph handler / service 边界，节点内部不碰网络或 ORM。
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class SearchDocState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    index: int = Field(description="材料在 prompt 中的序号，1 起始", ge=1)
    identity: str = Field(description="材料去重身份")
    title: str = Field(description="材料标题")
    url: str = Field(description="材料 URL")
    source: str = Field(description="来源名称")
    source_label: str = Field(description="来源标签", default="")
    snippet: str = Field(description="检索片段")
    published_at: str | None = Field(description="发布时间 ISO 字符串", default=None)
    source_kind: str = Field(description="来源类型", default="UNKNOWN")
    event_id: str | None = Field(description="落库后的 external_events.id", default=None)


__all__ = ["SearchDocState"]
