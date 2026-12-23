"""选题账本的纯逻辑：状态机、过期、问题归一化、组合平衡体检。

这里只放**能脱离数据库单测**的规则。``services/topic_ledger_service.py`` 负责
取数、事务和权限，把数据算成入参交给本模块；``models/topic_ledger.py`` 负责表。

## 为什么过期是「沉底」而不是「删除」

一条卡过期只说明「现在说不合适」，不说明「这个话题没有价值」。删掉它，
以后同类话题重新变热时就要从零再来；而且「哪些卡过期了」本身就是一条负样本
（时机不对 ≠ 题目不好）。所以 EXPIRED 是状态，不是 DELETE；还能复活回 SUGGESTED。

## 为什么状态机写在纯函数里

状态流转是这套账本唯一不可协商的契约（SELECTED 必须来自 promote；SPIKED 必须
带原因）。把它写成 ``ALLOWED_TRANSITIONS`` 数据表之后，service 只剩一句
「不在表里就 409」，单测可以覆盖每条边——不用起数据库、不用建租户。
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta


class CardOrigin:
    """三路供给。值直接落 ``topic_cards.origin``。"""

    DEMAND = "DEMAND"  # 需求侧：受众问题
    ASSET = "ASSET"  # 资产侧：自己的母题 / 立场 / 信号
    TRIGGER = "TRIGGER"  # 触发侧：热点 / 线索判定

    ALL: tuple[str, ...] = (DEMAND, ASSET, TRIGGER)


class CardStatus:
    """选题卡的六态。``ACTIVE`` 才会被过期扫描、才算「待处理」。"""

    SUGGESTED = "SUGGESTED"
    SHORTLISTED = "SHORTLISTED"
    SELECTED = "SELECTED"
    SPIKED = "SPIKED"
    EXPIRED = "EXPIRED"
    ARCHIVED = "ARCHIVED"

    ALL: tuple[str, ...] = (
        SUGGESTED,
        SHORTLISTED,
        SELECTED,
        SPIKED,
        EXPIRED,
        ARCHIVED,
    )
    #: 还没被决策的卡：可以流转、可以被过期扫描。
    ACTIVE: tuple[str, ...] = (SUGGESTED, SHORTLISTED)
    #: 已经有结论的卡（选定 / 放弃）。
    DECIDED: tuple[str, ...] = (SELECTED, SPIKED)
    #: 只能经 ``promote`` 进入 SELECTED 的源状态。
    PROMOTABLE: tuple[str, ...] = (SUGGESTED, SHORTLISTED)


class QuestionStatus:
    OPEN = "OPEN"
    ANSWERED = "ANSWERED"
    ARCHIVED = "ARCHIVED"

    ALL: tuple[str, ...] = (OPEN, ANSWERED, ARCHIVED)


class QuestionSource:
    MANUAL = "MANUAL"
    COMMENT = "COMMENT"
    DM = "DM"
    SEARCH = "SEARCH"
    SIGNAL = "SIGNAL"
    DISCUSSION = "DISCUSSION"
    OTHER = "OTHER"

    ALL: tuple[str, ...] = (MANUAL, COMMENT, DM, SEARCH, SIGNAL, DISCUSSION, OTHER)


#: PATCH 允许的流转（SELECTED 不在任何一条边里：它只能走 promote）。
ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    CardStatus.SUGGESTED: frozenset(
        {CardStatus.SHORTLISTED, CardStatus.SPIKED, CardStatus.EXPIRED}
    ),
    CardStatus.SHORTLISTED: frozenset(
        {CardStatus.SUGGESTED, CardStatus.SPIKED, CardStatus.EXPIRED}
    ),
    CardStatus.EXPIRED: frozenset({CardStatus.SUGGESTED}),
    CardStatus.SELECTED: frozenset(),
    CardStatus.SPIKED: frozenset(),
    CardStatus.ARCHIVED: frozenset(),
}

#: TRIGGER 卡的默认时效：72 小时后自动沉底（EMPTY 表示不过期）。
DEFAULT_TRIGGER_TTL = timedelta(hours=72)

#: 健康度阈值（可解释的常量，别藏进 SQL）。
HOT_DEPENDENCY_THRESHOLD = 0.7
MIN_SAMPLE_FOR_MIX = 5
BACKLOG_PENDING = 20
BACKLOG_OLDEST_DAYS = 14.0


class TransitionError(ValueError):
    """非法流转。service 捕获后转 409 ``CARD_TRANSITION_NOT_ALLOWED``。"""

    def __init__(self, current: str, target: str) -> None:
        super().__init__(f"{current} 不能流转到 {target}")
        self.current = current
        self.target = target


def can_transition(current: str, target: str) -> bool:
    """PATCH 是否允许 ``current -> target``。"""
    return target in ALLOWED_TRANSITIONS.get(current, frozenset())


def check_transition(current: str, target: str) -> None:
    if not can_transition(current, target):
        raise TransitionError(current, target)


def is_active(status: str) -> bool:
    return status in CardStatus.ACTIVE


def is_overdue(expires_at: datetime | None, now: datetime, *, status: str) -> bool:
    """ACTIVE 且到期 → 应被置为 EXPIRED。"""
    if expires_at is None or not is_active(status):
        return False
    return expires_at <= now


def default_expires_at(origin: str, now: datetime) -> datetime | None:
    """按来源给默认过期时间：只有触发侧会过期。"""
    if origin == CardOrigin.TRIGGER:
        return now + DEFAULT_TRIGGER_TTL
    return None


def can_promote(status: str) -> bool:
    """能不能走 promote（选定并举进七环）。"""
    return status in CardStatus.PROMOTABLE


# ------------------------------------------------------------------ 问题归一化

_WHITESPACE = re.compile(r"\s+")
#: 句首句尾的语气词/标点：不影响「问的是不是同一件事」。
_EDGE_PUNCT = " \t\r\n?？!！。.,，、;；:：~～…"


def normalize_question(text: str) -> str:
    """归一化问题文本：去空白、去首尾标点、转小写。

    只做**可逆性明确**的归一化：不删中间的标点、不做同义词替换——那会把两个
    不同的问题错误合并，而合并错了比不合并更糟（问题会被另一个问题的答案吃掉）。
    """
    collapsed = _WHITESPACE.sub("", text)
    return collapsed.strip(_EDGE_PUNCT).lower()


def question_key(text: str) -> str:
    """按归一化文本算去重键（sha256 十六进制，固定 64 字符）。

    用哈希而不是直接存原始问句：索引短、大小写与标点差异不会绕过唯一约束。
    """
    return hashlib.sha256(normalize_question(text).encode("utf-8")).hexdigest()


# ------------------------------------------------------------------ 账本健康度


@dataclass(frozen=True, slots=True)
class HealthWarning:
    """一条可解释的体检告警：代码 + 人话。"""

    code: str
    message: str
    value: float | None = None


@dataclass(frozen=True, slots=True)
class LedgerHealth:
    """组合平衡体检的结果（窗口 = 最近 ``window_days`` 天创建的卡）。"""

    window_days: int
    total: int
    by_origin: dict[str, int] = field(default_factory=dict)
    by_status: dict[str, int] = field(default_factory=dict)
    pending: int = 0
    oldest_pending_days: float | None = None
    overdue: int = 0
    #: TRIGGER / total；total=0 时为 0.0。
    hot_dependency: float = 0.0
    #: (DEMAND + ASSET) / total；total=0 时为 0.0。
    evergreen_share: float = 0.0
    #: SPIKED / (SELECTED + SPIKED)；没有结论时为 None。
    spike_rate: float | None = None
    warnings: list[HealthWarning] = field(default_factory=list)


def build_health(
    *,
    window_days: int,
    by_origin: Mapping[str, int],
    by_status: Mapping[str, int],
    oldest_pending_days: float | None,
    overdue: int,
) -> LedgerHealth:
    """把 service 的计数折成体检结果。

    算不出来的一律不编：total=0 时比例是 0.0、spike_rate 是 None；
    没有 pending 时 oldest_pending_days 是 None —— 都是「没有样本」，不是「零」。
    """
    origin_counts = {key: int(by_origin.get(key, 0)) for key in CardOrigin.ALL}
    status_counts = {key: int(by_status.get(key, 0)) for key in CardStatus.ALL}
    total = sum(origin_counts.values())

    hot_dependency = (origin_counts[CardOrigin.TRIGGER] / total) if total else 0.0
    evergreen_share = (
        (origin_counts[CardOrigin.DEMAND] + origin_counts[CardOrigin.ASSET]) / total
        if total
        else 0.0
    )

    pending = sum(status_counts[s] for s in CardStatus.ACTIVE)
    decided = status_counts[CardStatus.SELECTED] + status_counts[CardStatus.SPIKED]
    spike_rate = (status_counts[CardStatus.SPIKED] / decided) if decided else None

    warnings: list[HealthWarning] = []
    if total >= MIN_SAMPLE_FOR_MIX and hot_dependency >= HOT_DEPENDENCY_THRESHOLD:
        warnings.append(
            HealthWarning(
                code="HOT_DEPENDENCY",
                message=(
                    f"最近 {window_days} 天的 {total} 张选题卡里 "
                    f"{origin_counts[CardOrigin.TRIGGER]} 张来自热点"
                    f"（{hot_dependency:.0%}），常青内容供给不足"
                ),
                value=round(hot_dependency, 4),
            )
        )
    if total >= MIN_SAMPLE_FOR_MIX and evergreen_share == 0.0:
        warnings.append(
            HealthWarning(
                code="NO_EVERGREEN",
                message="最近窗口内没有一张常青卡（需求侧/资产侧），全部依赖触发侧",
                value=0.0,
            )
        )
    if pending >= BACKLOG_PENDING or (
        oldest_pending_days is not None and oldest_pending_days >= BACKLOG_OLDEST_DAYS
    ):
        warnings.append(
            HealthWarning(
                code="BACKLOG",
                message=(
                    f"待处理选题卡积压：{pending} 张待处理"
                    + (
                        f"，最老一张已放了 {oldest_pending_days:.1f} 天"
                        if oldest_pending_days is not None
                        else ""
                    )
                ),
                value=float(pending),
            )
        )
    if overdue > 0:
        warnings.append(
            HealthWarning(
                code="EXPIRY_OVERDUE",
                message=f"有 {overdue} 张卡已过期但尚未沉底（正常应由读路径的 expire_due 清掉）",
                value=float(overdue),
            )
        )

    return LedgerHealth(
        window_days=window_days,
        total=total,
        by_origin=origin_counts,
        by_status=status_counts,
        pending=pending,
        oldest_pending_days=oldest_pending_days,
        overdue=overdue,
        hot_dependency=round(hot_dependency, 4),
        evergreen_share=round(evergreen_share, 4),
        spike_rate=round(spike_rate, 4) if spike_rate is not None else None,
        warnings=warnings,
    )


# ------------------------------------------------------------------ 建卡与 promote

#: promote 卡时创建的任务类型的 dedupe 前缀：同一张卡只会建一次展开任务。
PROMOTE_DEDUPE_PREFIX = "topic-card:"


def promote_dedupe_key(card_id: object) -> str:
    return f"{PROMOTE_DEDUPE_PREFIX}{card_id}"


def direction_from_card(*, title: str, judgment: str | None, audience: str | None = None) -> str:
    """把选题卡压成七环的 seed 文本（``seed_type=direction``）。

    判断句是这张卡和「一个标题」的区别，必须带进去——不带，展开阶段就又回到
    「围绕标题搜观点」，写出来就还是描述。受众是可选的上下文。
    """
    parts = [title.strip()]
    if judgment and judgment.strip():
        parts.append(f"判断：{judgment.strip()}")
    if audience and audience.strip():
        parts.append(f"受众：{audience.strip()}")
    return "\n".join(parts)
