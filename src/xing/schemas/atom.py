"""知识原子的结构化输出契约。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class Atom(BaseModel):
    """从正文抽出的最小判断单元。"""

    kind: Literal["OPINION", "KNOWLEDGE", "CASE", "EXPERIENCE"] = Field(description="原子类型")
    statement: str = Field(
        description="压缩后的陈述，不引入原文没有的信息", min_length=1, max_length=240
    )
    quote: str = Field(description="原文中逐字连续的一段引文", min_length=6, max_length=1000)


class AtomBatch(BaseModel):
    atoms: list[Atom] = Field(description="抽出的原子", default_factory=list, max_length=20)


__all__ = ["Atom", "AtomBatch"]
