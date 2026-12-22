"""知识调用记账：RETRIEVED / INJECTED / CITED 三档。

## 为什么是日聚合而不是事件表

一次写作会命中几十条原子，`INJECTED` 再把它们写一遍，三个月的量级是几十万行，
而所有报表只问「这周哪些素材被用过、用了几次」。逐次事件在这个问题上只增加
写入成本和清理负担，不增加信息。

真正需要逐次记录的是「人接受 / 人否掉」（`knowledge_usage_events`）：它低频、
不可重算、且是最值钱的信号 —— 被召回又被明确否掉，说明检索排序有问题。那张
表单独在 P2 落，不混进日聚合，否则「有人看过」和「有人点过」会被压成同一个数。

## 为什么检索路径用独立短事务记账

`search()` 是读路径。把计数 upsert 塞进调用方事务，有两个坏结果：

1. 调用方回滚（agent 重试、校验失败），命中记录一起消失 —— 而「被检索到过」
   这件事已经发生了；
2. 明白无误的读接口（GET /search）因为一次计数失败而 500。素材被搜到是主
   结果，记账失败只该是一条告警。

所以读路径走 `record_detached()`：自带 RLS 上下文的短事务，失败只记日志。
写作/发布链路本来就是写事务，用 `record()` 参与主事务即可。
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import UUID

import structlog
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

log = structlog.get_logger(__name__)

#: 允许的账档。写错一个字符串会让报表永久少一档，而日聚合没有「原始事件」
#: 可以回溯重算 —— 在入口就拒绝，而不是等主键 CHECK 报错。
STAGES = frozenset({"RETRIEVED", "INJECTED", "CITED"})

#: 人工事件的两种结果。它们不进球赛计数：接受 / 否掉是判断，不是命中次数。
EVENT_TYPES = frozenset({"ACCEPTED", "REJECTED"})

#: 调用率的分母门槛：入库满这么多天才算「本可以被用」。
#: 改这个数会让历史报表口径漂移，所以它是常量而不是请求参数 —— 请求参数只是
#: 覆盖它，默认值必须写死在这里。
DEFAULT_STALE_DAYS = 30

_UPSERT = text(
    """
    INSERT INTO knowledge_usage_daily (workspace_id, item_id, day, stage, hits)
    VALUES (:workspace_id, :item_id, :day, :stage, :hits)
    ON CONFLICT (workspace_id, item_id, day, stage)
    DO UPDATE SET hits = knowledge_usage_daily.hits + EXCLUDED.hits
    """
)


def _params(
    workspace_id: UUID,
    item_ids: list[UUID],
    stage: str,
    day: date,
    hits: int,
) -> list[dict[str, object]]:
    if stage not in STAGES:
        raise ValueError(f"unknown usage stage: {stage}")
    # 去重：同一条原子在一次检索里命中多个切片是常态。按切片数累加会让
    # 「一条长文档切了 20 片」看起来比「切了 2 片」更受欢迎。
    unique = list(dict.fromkeys(item_ids))
    return [
        {
            "workspace_id": str(workspace_id),
            "item_id": str(item_id),
            "day": day,
            "stage": stage,
            "hits": hits,
        }
        for item_id in unique
    ]


async def record(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    item_ids: list[UUID] | tuple[UUID, ...] | set[UUID],
    stage: str,
    day: date | None = None,
    hits: int = 1,
) -> int:
    """在调用方事务里累加计数。返回实际写入的 item 数（已去重）。

    **不 commit。** 由调用方决定何时提交 —— 这个函数在写作链路里和主事务
    同生共死，才有「稿子写成了、记账也在」的原子性。
    """
    if not item_ids or hits <= 0:
        return 0
    rows = _params(workspace_id, list(item_ids), stage, day or _today(), hits)
    await session.execute(_UPSERT, rows)
    return len(rows)


async def record_detached(
    *,
    workspace_id: UUID,
    item_ids: list[UUID] | tuple[UUID, ...] | set[UUID],
    stage: str,
    day: date | None = None,
    hits: int = 1,
) -> int:
    """独立短事务记账。给读路径用：检索、prompt 构建。

    失败只告警，不抛。检索结果已经拿到了，不该因为一次计数写失败而失败。

    **走 worker 连接（BYPASSRLS），不走应用连接。** 原因不是图省事：

    - 读路径没有「当前用户」——``search()`` 的入参只有 workspace_id。应用角色
      的 policy 要求 ``is_workspace_member(workspace_id)``，而该函数读
      ``app.current_user_id()``；没有用户上下文时它恒为 false，写入会被拒，
      且错误看起来像权限配置错了。
    - 记账是系统事实（「这条被检索到了」），不是用户动作。让它可以被任意
      成员身份伪造，反而是个更差的口径。

    代价是这条连接绕过 RLS —— 所以 ``workspace_id`` 只能来自已鉴权的调用方，
    且语句里显式写入该列，不接受任何「从 item 推租户」的省略。
    """
    if not item_ids or hits <= 0:
        return 0

    # 延迟导入：``db.worker`` 在导入时建引擎，而本模块也被测试直接导入。
    from xing.db.worker import WorkerSession, bind_worker_tenant

    rows = _params(workspace_id, list(item_ids), stage, day or _today(), hits)
    try:
        with bind_worker_tenant(workspace_id=workspace_id):
            async with WorkerSession() as session:
                await session.execute(_UPSERT, rows)
                await session.flush()
        return len(rows)
    except Exception:  # noqa: BLE001 - 记账不是主路径，不能把检索带崩
        log.warning(
            "knowledge.usage_record_failed",
            workspace_id=str(workspace_id),
            stage=stage,
            items=len(rows),
            exc_info=True,
        )
        return 0


def _today() -> date:
    """按 UTC 取日。

    用 UTC 而不是本地时区：日聚合只有一条时间线，混时区会让「昨天」出现两次
    或缺失。报表展示时再转本地时区，那是展示层的事。
    ``datetime.now(UTC).date()`` 而不是 ``date.today()`` —— 后者取服务器本地时区。
    """
    return datetime.now(UTC).date()


#: 匹配 CITED 的最短片段。20 字以下的一句话（「这很关键」）在成稿里出现几乎
#: 是偶然，计入引用率就是往分子里灌水。
MIN_CITED_CHARS = 20

#: 没有 ``evidence_quote`` 的条目（导入资料的 body 就是全文）用切片开头匹配。
#: 取 60 字：短到能匹配上成稿里的一段转述，长到不太可能偶然撞上。
_SNIPPET_CHARS = 60


def _normalize(text: str) -> str:
    """折叠空白后再比。成稿会换行、会在段间插空行，原样子串比对必然失败。"""
    return " ".join(text.split())


async def cited_item_ids(
    session: AsyncSession,
    *,
    item_ids: list[UUID] | tuple[UUID, ...] | set[UUID],
    body: str,
    snippets: list[tuple[UUID, str]] | None = None,
) -> list[UUID]:
    """成稿正文里真的出现了原文的那些 item。

    纯子串匹配，不调模型 —— 这是三档记账里唯一「能便宜地做到准确」的一档：
    引用是照抄还是没引用，字符串自己会说话。因此它也有一条必须承认的局限：
    完全改写的转述不算引用。宁可漏记，不可错记 —— 调用率是用来判断素材价值的，
    虚高的分子会让一堆没被用过的素材看起来像主力。

    ``snippets`` 是本次注入的切片正文，用来兜底没有 ``evidence_quote`` 的条目
    （导入资料的 ``body`` 是整篇，不能整篇当 needle）。
    """
    ids = list(dict.fromkeys(item_ids))
    if not ids or not body:
        return []

    from xing.models.knowledge import KnowledgeItem

    rows = (
        await session.execute(
            select(KnowledgeItem.id, KnowledgeItem.evidence_quote).where(
                KnowledgeItem.id.in_(ids)
            )
        )
    ).all()
    quotes = {row.id: row.evidence_quote for row in rows}
    snippet_map = dict(snippets or ())

    haystack = _normalize(body)
    cited: list[UUID] = []
    for item_id in ids:
        quote = (quotes.get(item_id) or "").strip()
        needle = _normalize(quote) if quote else _normalize(snippet_map.get(item_id, ""))
        if not quote:
            needle = needle[:_SNIPPET_CHARS]
        if len(needle) >= MIN_CITED_CHARS and needle in haystack:
            cited.append(item_id)
    return cited


async def record_event(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    item_id: UUID,
    event_type: str,
    topic_id: UUID | None = None,
    content_id: UUID | None = None,
    agent_run_id: UUID | None = None,
) -> UUID:
    """记录一次人工接受 / 否掉。**不 commit。**

    与日聚合分开：那张表回答「用了几次」，这张表回答「哪一次被谁否掉」。
    事件永远不重算，所以调用方必须和服务动作在同一个事务里提交。
    """
    if event_type not in EVENT_TYPES:
        raise ValueError(f"unknown usage event: {event_type}")

    from xing.models.knowledge import KnowledgeUsageEvent

    event = KnowledgeUsageEvent(
        workspace_id=workspace_id,
        item_id=item_id,
        event_type=event_type,
        topic_id=topic_id,
        content_id=content_id,
        agent_run_id=agent_run_id,
    )
    session.add(event)
    await session.flush()
    return event.id


def usage_rate(used: int, eligible: int) -> float:
    """调用率。分母为 0 时返回 0.0。

    ``0.0`` 在这里有两种含义（「一条可评估的都没有」和「一条都没用过」），
    返回值表达不了这个区别。所以调用方**必须**同时看 ``eligible``：
    ``eligible == 0`` 时该显示「暂无数据」，而不是「0%」。
    """
    if eligible <= 0:
        return 0.0
    return round(used / eligible, 4)


__all__ = [
    "DEFAULT_STALE_DAYS",
    "EVENT_TYPES",
    "MIN_CITED_CHARS",
    "STAGES",
    "cited_item_ids",
    "record_event",
    "record",
    "record_detached",
    "usage_rate",
]
