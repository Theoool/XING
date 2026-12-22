"""展开选题域的数据类型（从 graph_expander_support 拆出，控制单文件体量）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from xing.schemas.expander import GroundedCandidate
from xing.search import SearchDoc, SearchOptions

#: 每条 query 取几条。展开要的是「不同声音」，不是「同一件事的十篇转载」。
SEARCH_PER_QUERY = 6


@dataclass(frozen=True, slots=True)
class _Doc:
    """一篇落库的材料 + 它在 prompt 里的编号。"""

    index: int
    doc: SearchDoc
    event_id: UUID
    #: 来源类型（MEDIA / UGC / ...）。跟着材料走，覆盖率统计直接读它。
    source_kind: str = "UNKNOWN"


@dataclass(frozen=True, slots=True)
class _Retrieval:
    """一条**真正要执行**的检索：词 + 查哪一层 + 下发的参数。

    和执行结果分开，是因为这三样都要进轨迹。只记 query 文本的话，
    「为什么这一轮一条 UGC 都没有」就没法回答 —— 可能是没查那一层，
    也可能是查了但被域名限制卡死了。
    """

    text: str
    #: MEDIA（媒体层）/ DISCUSSION（讨论层）/ SUPPLEMENT（补采）
    layer: str
    target: str | None = None
    options: SearchOptions = field(default_factory=SearchOptions)
    limit: int = SEARCH_PER_QUERY


@dataclass(frozen=True, slots=True)
class _RoundTrace:
    """一条检索的取证记录。一列对一列地落 ``retrieval_traces``。"""

    seq: int
    retrieval: _Retrieval
    provider: str
    status: str = "OK"
    latency_ms: int = 0
    result_count: int = 0
    new_count: int = 0
    options: dict[str, Any] = field(default_factory=dict)
    docs: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None


@dataclass(frozen=True, slots=True)
class Stance:
    """一条通过机检的立场。``event_id`` 是它的出处。"""

    event_id: UUID
    label: str
    camp: str
    claim: str
    audience: str
    quote: str


@dataclass(frozen=True, slots=True)
class _Grounded:
    """一个引用了真实立场的候选。``indexes`` 已去重、已校验。"""

    candidate: GroundedCandidate
    indexes: tuple[int, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class _Supplement:
    """补采一轮的结果。``queries`` 为空表示这一轮没发生。"""

    queries: tuple[str, ...] = field(default_factory=tuple)
    docs: int = 0
    #: 补回来的材料按来源类型的分布，和首轮合并后才能代表整个材料池。
    source_mix: dict[str, int] = field(default_factory=dict)
    stances: tuple[Stance, ...] = field(default_factory=tuple)
    dropped_stances: int = 0
    duplicate_stances: int = 0
    missing_before: tuple[str, ...] = field(default_factory=tuple)
    missing_after: tuple[str, ...] = field(default_factory=tuple)

    @property
    def ran(self) -> bool:
        return bool(self.queries)


def _supplement_output(supplement: _Supplement) -> dict[str, Any]:
    """补采的可序列化留痕。没发生补采时也给出 missing_after。"""
    return {
        "rounds": 1 if supplement.ran else 0,
        "queries": list(supplement.queries),
        "new_docs": supplement.docs,
        "new_stances": len(supplement.stances),
        "duplicate_stances": supplement.duplicate_stances,
        "dropped_stances": supplement.dropped_stances,
        "missing_before": list(supplement.missing_before),
        "missing_after": list(supplement.missing_after),
    }
