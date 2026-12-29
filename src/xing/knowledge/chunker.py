
from __future__ import annotations

import math
from dataclasses import dataclass

from langchain_text_splitters import RecursiveCharacterTextSplitter

#: 目标块大小（token）。见模块注释。
CHUNK_TOKENS = 512

#: 相邻块的重叠（token）。
CHUNK_OVERLAP = 64

#: 单条知识最多切多少块。超过就拒绝，而不是默默把一次上传变成上千次向量化调用。
#: 4000 块 ≈ 200 万字，已经远超「一份文档」的合理规模。
MAX_CHUNKS = 4000

#: 中文优先的分隔符。顺序即优先级：先按段落，再按句子，最后才硬切。
SEPARATORS = ["\n\n", "\n", "。", "！", "？", "；", "…", "，", " ", ""]


@dataclass(frozen=True, slots=True)
class Chunk:
    """一个检索单位。``seq`` 从 0 起，同一条知识内唯一。"""

    seq: int
    content: str
    token_count: int


class TooManyChunks(ValueError):
    """切出来的块数超过 ``MAX_CHUNKS``。"""


def estimate_tokens(text: str) -> int:
    """按字符类别估算 token 数。上界性质见模块注释。

    空白不计：分词器不会把连续的换行/缩进各算一个 token。
    """
    if not text:
        return 0
    wide = sum(1 for char in text if not char.isspace() and ord(char) > 0x2E7F)
    narrow = sum(1 for char in text if not char.isspace() and ord(char) <= 0x2E7F)
    return wide + math.ceil(narrow / 4)


def split_text(
    text: str,
    *,
    max_tokens: int = CHUNK_TOKENS,
    overlap: int = CHUNK_OVERLAP,
) -> list[Chunk]:
    """把一段正文切成 ``Chunk`` 列表。空文本返回空列表。

    重叠必须小于 ``max_tokens``：相等时切分器会一直原地踏步（每块都要包含
    上一块的全部内容）。这里直接断言，而不是让它在生产上转成死循环。
    """
    if overlap >= max_tokens:
        raise ValueError(f"重叠 {overlap} 必须小于块大小 {max_tokens}")
    body = text.strip()
    if not body:
        return []

    splitter = RecursiveCharacterTextSplitter(
        separators=SEPARATORS,
        chunk_size=max_tokens,
        chunk_overlap=overlap,
        length_function=estimate_tokens,
        keep_separator=True,
        # 块首尾的空白没有语义，留着只会让同一句话在两个块里长得不一样。
        strip_whitespace=True,
    )
    pieces = [piece for piece in splitter.split_text(body) if piece.strip()]
    if len(pieces) > MAX_CHUNKS:
        raise TooManyChunks(
            f"这份内容切出 {len(pieces)} 块，超过上限 {MAX_CHUNKS}（约 "
            f"{MAX_CHUNKS * max_tokens // 10000} 万字）。请拆分后再上传。"
        )
    return [
        Chunk(seq=index, content=piece, token_count=estimate_tokens(piece))
        for index, piece in enumerate(pieces)
    ]


__all__ = [ 
    "CHUNK_OVERLAP",
    "CHUNK_TOKENS",
    "MAX_CHUNKS",
    "SEPARATORS",
    "Chunk",
    "TooManyChunks",
    "estimate_tokens",
    "split_text",
]
