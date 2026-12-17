"""历史反馈先验：把「用户过去采纳了哪些栏目」折成一个有界重排系数。

发现页推荐里的 ``fit`` 全部来自静态判据（画像 / 战略 / 资产 / 栏目份额），看不出账号
最近实际在采纳什么。这里补上反馈回流：按栏目统计线索判定后的真实去向，用 Beta
平滑压成 0.85~1.15 的乘性系数，乘在 ``fit`` 上。

刻意保守的三条边界：

* 只统计当前判据版本（``brief_version``）、``tier='topic'``、``clue_index=0`` 的判定；
  判据一换，旧版栏目含义可能已经变了，先验回到中性 1.0，不猜。
* Beta 先验强度 6（先当作 3 采纳 / 3 忽略）：没有历史时 adoption=0.5 → 系数=1.0，
  新账号完全不受影响；样本少时也只轻微偏移。
* 上下界 0.85~1.15：只能在同档候选之间微调次序，不能把低分候选抬过明显更强的。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.models.lead import LeadVerdict

ADOPTED_STATUSES: tuple[str, ...] = ("TOPIC", "RESEARCHING", "SAVED")
IGNORED_STATUS = "IGNORED"
MIN_FACTOR = 0.85
MAX_FACTOR = 1.15
PRIOR_STRENGTH = 6.0
PRIOR_ADOPTION = 0.5
WINDOW_DAYS = 60


@dataclass(frozen=True, slots=True)
class PillarAdoption:
    pillar_id: str
    adopted: int = 0
    ignored: int = 0

    @property
    def decided(self) -> int:
        return self.adopted + self.ignored

    @property
    def adoption(self) -> float:
        return (self.adopted + PRIOR_STRENGTH * PRIOR_ADOPTION) / (
            self.decided + PRIOR_STRENGTH
        )

    @property
    def factor(self) -> float:
        return round(MIN_FACTOR + (MAX_FACTOR - MIN_FACTOR) * self.adoption, 4)


@dataclass(frozen=True, slots=True)
class FeedbackPrior:
    pillars: Mapping[str, PillarAdoption]

    def factor(self, pillar_id: str | None) -> float:
        if not pillar_id:
            return 1.0
        item = self.pillars.get(pillar_id)
        return item.factor if item is not None else 1.0

    def reason(self, pillar_id: str | None, name: str | None = None) -> str | None:
        if not pillar_id:
            return None
        item = self.pillars.get(pillar_id)
        if item is None or item.decided == 0:
            return None
        label = name or pillar_id
        return f"栏目「{label}」历史采纳 {item.adopted}/{item.decided}"


EMPTY_PRIOR = FeedbackPrior(pillars={})


def build_prior(pillar_counts: Mapping[str, Mapping[str, int]]) -> FeedbackPrior:
    """从 ``{pillar_id: {status: count}}`` 构造先验（纯函数，测试直接用）。"""
    pillars: dict[str, PillarAdoption] = {}
    for pillar_id, counts in pillar_counts.items():
        adopted = sum(int(counts.get(status, 0)) for status in ADOPTED_STATUSES)
        ignored = int(counts.get(IGNORED_STATUS, 0))
        if adopted == 0 and ignored == 0:
            continue
        pillars[pillar_id] = PillarAdoption(
            pillar_id=pillar_id, adopted=adopted, ignored=ignored
        )
    return FeedbackPrior(pillars=pillars)


async def load(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    brief_version: str,
    now: datetime | None = None,
) -> FeedbackPrior:
    cutoff = (now or datetime.now(UTC)) - timedelta(days=WINDOW_DAYS)
    rows = (
        await session.execute(
            select(LeadVerdict.pillar_id, LeadVerdict.status, func.count())
            .where(
                LeadVerdict.workspace_id == workspace_id,
                LeadVerdict.brief_version == brief_version,
                LeadVerdict.tier == "topic",
                LeadVerdict.clue_index == 0,
                LeadVerdict.pillar_id.is_not(None),
                LeadVerdict.status.in_((*ADOPTED_STATUSES, IGNORED_STATUS)),
                LeadVerdict.judged_at >= cutoff,
            )
            .group_by(LeadVerdict.pillar_id, LeadVerdict.status)
        )
    ).all()
    counts: dict[str, dict[str, int]] = {}
    for pillar_id, status, count in rows:
        if pillar_id is None:
            continue
        counts.setdefault(str(pillar_id), {})[str(status)] = int(count)
    return build_prior(counts)
