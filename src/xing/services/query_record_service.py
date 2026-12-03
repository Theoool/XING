"""查询台账：把一次「问」写成一行，不读它。

## 为什么记

不是为了做缓存。是为了回答三个以后一定会被问到的问题：

1. 同一个问题，用户到底问过几遍？（决定 L1 值不值得做）
2. 两周后资产改了，当时那份结果还能不能拿来用？（``snapshot`` 回答）
3. 这段结论当时是从哪几块字里推出来的？（``hits`` 回答，也是「可追溯」的地基）

## 三件不做的事

1. **不在这里做检索。** 这里只负责「把已经发生的事写下来」。在检索函数内部
   埋点会把测试和批量任务一起污染 —— 一次批量回填会写爆这张表。
2. **不留结论。** 存结论、摘要、衰减分数，就让这张表长成「复杂记忆系统」。
   它记的是查询，不是知识。
3. **不用后台任务写。** ``asyncio.create_task`` 或线程写意味着「记录失败」变成
   静默丢数据，而测试里无法断言。写入与业务同事务。

## 快照为什么比设计文档多两个键

见 ``alembic/versions/0023_query_records.py`` 的文件头。一句话：WORKSPACE 范围的
ASK 同时查 ``knowledge_chunks``，只盯 ``contents`` 会在知识库变化时给出**假命中**。
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Iterable, Mapping
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from xing.models.query_record import QueryRecord

#: 入口类型常量。字符串在库里是 CHECK 约束，这里只是为了少写引号拼错。
ORIGIN_ASK = "ASK"
ORIGIN_SEARCH = "SEARCH"

OUTCOME_HIT = "HIT"
OUTCOME_EMPTY = "EMPTY"
OUTCOME_SAVED = "SAVED_AS_ASSET"

#: 意图分类规则。**顺序即优先级，命中即止** —— 所以 COMPARE 必须排在
#: SYNTHESIZE 前面：「两者的区别是什么，帮我总结一下」是在比，不是在总结。
#:
#: 判错的成本很低（只是分类不准，影响统计不影响正确性），所以不引模型。
INTENT_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("COMPARE", ("对比", "区别", "差异", "vs", "相比", "比较")),
    ("SYNTHESIZE", ("总结", "归纳", "提炼", "梳理", "概括")),
    ("VERIFY", ("有没有", "是否", "真的", "属实", "依据", "出处")),
    ("DRAFT_INPUT", ("写", "起草", "生成", "改成")),
)

#: 归一化第 4 步的折叠表。上限 20 条：词表越长越难维护，而这一层的收益
#: 只体现在「两条本应合并的查询有没有合并」，够用即可。
#:
#: **顺序有约束**：折叠是单遍替换，所以前一条的输出必须能被后一条继续折叠。
#: ``咋`` 必须排在 ``怎么写`` 前面 —— 否则「咋写」第一次变成「怎么写」，
#: 第二次才变「如何写」，归一化不幂等，同一句话会因为没有 hash 命中而被
#: 当成两个意图（这正是 L1 要避免的）。
FOLD: tuple[tuple[str, str], ...] = (
    ("总结一下", "总结"),
    ("归纳一下", "归纳"),
    ("概括一下", "概括"),
    ("梳理一下", "梳理"),
    ("看一下", "看"),
    ("说一下", "说"),
    ("咋", "怎么"),
    ("怎么写", "如何写"),
)

#: 第 2 步：语气前缀。只在前缀位置去，句中不动。
POLITE_PREFIXES: tuple[str, ...] = (
    "帮我",
    "请帮我",
    "请",
    "麻烦",
    "能不能",
    "可不可以",
    "我想知道",
    "想问一下",
    "问一下",
)

#: 第 3 步：句末语气词与句末标点。会被反复剥离直到不再命中，
#: 因为「……吗？」这种双层结尾很常见。
TRAILING = "吗呢吧啊?？。！!~～"

_TRAILING_RE = re.compile(r"[\s" + re.escape(TRAILING) + r"]+$")
_WS_RE = re.compile(r"\s+")
_PUNCT_SPACE_RE = re.compile(r"\s*([，。！？、；：,.!?;:])\s*")
_FULLWIDTH = {code: code - 0xFEE0 for code in range(0xFF01, 0xFF5F)}
_FULLWIDTH[0x3000] = 0x20
_QUOTES = str.maketrans({"“": '"', "”": '"', "‘": '"', "’": '"'})


def classify_intent(intent_text: str) -> str:
    """按关键词判定意图类型。默认 ``LOOKUP``。

    用 ``lower()`` 是为了 ``VS`` / ``vs`` 都能命中；中文不受影响。
    """
    lowered = intent_text.lower()
    for kind, keywords in INTENT_RULES:
        if any(keyword in lowered for keyword in keywords):
            return kind
    return "LOOKUP"


def normalize_intent(intent_text: str) -> str:
    """六步归一化。**幂等** —— 对结果再跑一次，输出必须完全相同。

    不排序、不删词：中文语序承载语义，「猫追狗」和「狗追猫」排序后会合并成
    一条，那是最危险的一类错误（看起来省了，实际答非所问）。
    """
    # 1. 全角转半角 + 引号统一 + 去首尾空白
    value = intent_text.translate(_FULLWIDTH).translate(_QUOTES).strip()

    # 2. 去礼貌前缀。循环是因为可能叠加（「请帮我」= 「请」+「帮我」），
    #    而 POLITE_PREFIXES 里长串排在短串前面，单次遍历也能吃掉大多数。
    changed = True
    while changed:
        changed = False
        for prefix in POLITE_PREFIXES:
            if value.startswith(prefix):
                value = value[len(prefix) :].strip()
                changed = True

    # 3. 去句末语气词与标点（可能有多层，「……吗？」）
    value = _TRAILING_RE.sub("", value)

    # 4. 动词折叠
    for source, target in FOLD:
        value = value.replace(source, target)

    # 5. 空白归一 + 去标点两侧空格
    value = _PUNCT_SPACE_RE.sub(r"\1", _WS_RE.sub(" ", value)).strip()

    return value


def intent_hash(intent_norm: str) -> str:
    """``sha256(intent_norm)`` 的十六进制。

    存文本不存 bytea：它只在等值比较和日志里出现，人类可读比省 32 字节重要。
    """
    return hashlib.sha256(intent_norm.encode("utf-8")).hexdigest()


def scope_of(scope_type: str | None, scope_id: UUID | None = None) -> dict[str, Any]:
    """把会话/接口的范围参数变成可存的形状。"""
    kind = (scope_type or "WORKSPACE").upper()
    return {"type": kind, "ids": [str(scope_id)] if scope_id is not None else []}


def _canonical(payload: Any) -> str:
    """稳定序列化：``sort_keys`` 保证同一个字典的不同插入顺序得到同一个哈希。"""
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def scope_hash(scope: Mapping[str, Any]) -> str:
    return hashlib.sha256(_canonical(scope).encode("utf-8")).hexdigest()


def hit_entry(
    *,
    rank: int,
    chunk_id: UUID,
    source_type: str,
    source_id: UUID,
    score: float,
    hit_path: str | None,
) -> dict[str, Any]:
    """一条命中的形状。**只在服务端构造，不从请求体接收。**

    ``rank`` 从 1 开始，是「喂给模型时的顺序」，不是 RRF 名次 —— 两者在
    ASK 里不同（跨源融合后重新排序），复用时需要的是前者。
    """
    return {
        "rank": rank,
        "chunk_id": str(chunk_id),
        "source_type": source_type,
        "source_id": str(source_id),
        "score": round(float(score), 6),
        "hit_path": hit_path,
    }


async def capture_snapshot(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    scope: Mapping[str, Any],
) -> dict[str, Any]:
    """采集「这份结果在什么数据状态下成立」。

    必须与检索在**同一事务**里取，否则会出现「先检索、后取快照、期间资产被改」
    的窗口 —— 那个窗口里写下的快照会让一份过期结果看起来仍然有效。

    四个内容的键 + 两个知识的键：

    - ``max_updated_at``：捕获改稿
    - ``chunk_count``：捕获新增/删除（只数可见的，归档的不算）
    - ``archived_count``：捕获归档 —— 归档会改变检索可见集，但不一定改
      ``updated_at``，所以必须单独数
    - ``deleted_count``：捕获进回收站。软删除不删行，``max_updated_at``
      也不一定变，必须单独数，否则未来短路会复用一篇已进回收站的结果
    - ``scope_hash``：范围本身变了（例如从整个工作区切到某一篇），快照自然不同
    - ``knowledge_max_updated_at`` / ``knowledge_chunk_count``：见文件头
    """
    ids = scope.get("ids") or []
    asset_id = ids[0] if scope.get("type") == "ASSET" and ids else None

    row = (
        await session.execute(
            text(
                """
                SELECT max(ct.updated_at) AS max_updated_at,
                       count(ch.id) FILTER (
                           WHERE ct.status <> 'ARCHIVED' AND ct.deleted_at IS NULL
                       ) AS chunk_count,
                       count(DISTINCT ct.id) FILTER (
                           WHERE ct.status = 'ARCHIVED' AND ct.deleted_at IS NULL
                       ) AS archived_count,
                       count(DISTINCT ct.id) FILTER (WHERE ct.deleted_at IS NOT NULL)
                           AS deleted_count
                  FROM contents ct
                  LEFT JOIN content_chunks ch
                    ON ch.content_id = ct.id
                   AND ch.workspace_id = ct.workspace_id
                   AND ch.version_number = ct.current_version_number
                 WHERE ct.workspace_id = CAST(:ws AS uuid)
                   AND (
                        CAST(:asset_id AS uuid) IS NULL
                        OR ct.id = CAST(:asset_id AS uuid)
                   )
                """
            ),
            {"ws": str(workspace_id), "asset_id": asset_id},
        )
    ).one()

    knowledge = (
        await session.execute(
            text(
                """
                SELECT max(i.updated_at) AS max_updated_at,
                       count(c.id) AS chunk_count
                  FROM knowledge_items i
                  LEFT JOIN knowledge_chunks c ON c.item_id = i.id
                 WHERE i.workspace_id = CAST(:ws AS uuid)
                """
            ),
            {"ws": str(workspace_id)},
        )
    ).one()

    return {
        "max_updated_at": row.max_updated_at.isoformat() if row.max_updated_at else None,
        "chunk_count": int(row.chunk_count or 0),
        "archived_count": int(row.archived_count or 0),
        "deleted_count": int(row.deleted_count or 0),
        "scope_hash": scope_hash(scope),
        "knowledge_max_updated_at": (
            knowledge.max_updated_at.isoformat() if knowledge.max_updated_at else None
        ),
        "knowledge_chunk_count": int(knowledge.chunk_count or 0),
    }


async def record(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    origin_type: str,
    intent_text: str,
    scope: Mapping[str, Any],
    plan: Mapping[str, Any],
    hits: Iterable[Mapping[str, Any]],
    latency_ms: int,
    origin_id: UUID | None = None,
    actor_id: UUID | None = None,
    snapshot: Mapping[str, Any] | None = None,
    embed_ms: int | None = None,
) -> UUID:
    """写一行台账，返回记录 id。

    不 commit：与调用方的主流程同一个事务。中途抛异常时这条记录一起回滚，
    这正是我们要的 —— 没发生过的查询不该留下台账。

    ``outcome`` 在这里只能是 ``HIT`` / ``EMPTY``：只有用户点了「保存为资产」，
    结局才会变成 ``SAVED_AS_ASSET``，那一步在 ``mark_outcome``。
    """
    entries = list(hits)
    intent_norm = normalize_intent(intent_text)
    row = QueryRecord(
        workspace_id=workspace_id,
        origin_type=origin_type,
        origin_id=origin_id,
        actor_id=actor_id,
        intent_kind=classify_intent(intent_text),
        intent_text=intent_text,
        intent_norm=intent_norm,
        intent_hash=intent_hash(intent_norm),
        scope=dict(scope),
        plan=dict(plan),
        hits=[dict(entry) for entry in entries],
        hit_count=len(entries),
        snapshot=dict(snapshot) if snapshot is not None else {},
        outcome=OUTCOME_HIT if entries else OUTCOME_EMPTY,
        latency_ms=max(int(latency_ms), 0),
        embed_ms=embed_ms,
    )
    session.add(row)
    # flush 而不是 commit：拿到 id 的同时把「它属于哪个事务」交给调用方。
    await session.flush()
    return row.id


async def mark_outcome(session: AsyncSession, record_id: UUID | None, outcome: str) -> None:
    """回填结局。**这是这张表唯一允许的更新。**

    只允许往终态走：``HIT``/``EMPTY`` → ``SAVED_AS_ASSET``。反过来不行，
    因为「查到了之后被保存成资产」是不可撤销的事实，而「保存过又变成没查到」
    没有意义，只会让统计变脏。
    """
    if record_id is None:
        return
    row = await session.get(QueryRecord, record_id)
    if row is None or row.outcome not in (OUTCOME_HIT, OUTCOME_EMPTY):
        return
    if outcome not in (OUTCOME_SAVED,):
        return
    row.outcome = outcome


class Timer:
    """量一次检索的花费。

    用 ``perf_counter`` 而不是 ``time()``：墙上时钟会被 NTP 校正，
    一次调校可能让耗时变成负数或跳几分钟。
    """

    __slots__ = ("_start",)

    def __init__(self) -> None:
        self._start = time.perf_counter()

    @property
    def ms(self) -> int:
        return int((time.perf_counter() - self._start) * 1000)


__all__ = [
    "FOLD",
    "INTENT_RULES",
    "ORIGIN_ASK",
    "ORIGIN_SEARCH",
    "OUTCOME_EMPTY",
    "OUTCOME_HIT",
    "OUTCOME_SAVED",
    "Timer",
    "capture_snapshot",
    "classify_intent",
    "hit_entry",
    "intent_hash",
    "mark_outcome",
    "normalize_intent",
    "record",
    "scope_hash",
    "scope_of",
]
