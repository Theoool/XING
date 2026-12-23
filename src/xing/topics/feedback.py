"""反馈回流：把发布后的表现折成有界的选择偏好（纯函数，不碰数据库）。

链路是既有的：``topic_cards.expand_task_id → topics.seed_task_id →
contents.topic_id → productions.content_id → publications.production_id →
performance_snapshots.publication_id``。service 负责取数，这里只回答「怎么算」。

## 三条口径（都可解释）

1. **一条发布取哪个快照**：按 :data:`BUCKET_PREFERENCE` 取最成熟的那个桶
   （7D → 30D → 24H → 6H → 1H）。跨内容比较必须同口径，所以每条发布只取一个桶，
   不把不同年龄的快照加在一起。
2. **一张卡的表现分**：互动率优先（平台给了 ``engagement_rate`` 就用它；没有就用
   ``(likes+comments+shares+saves)/views``）；没有互动率退到完读率；都没有 → None。
   绝对量（播放数）不进分数——账号大小不同，只跟自己的其它已发卡比。
3. **组（系列 / 来源 / 栏目）的系数**：组内已发卡的表现分先换成**分位**（0–1，
   在同账号全部已发卡里排第几），再按 Beta 先验收缩到 0.85–1.15 的乘性系数——
   与 ``feedback_prior`` 同一套边界：先验强度 6、先验 0.5，无样本 = 1.0。

系数是 0.85–1.15 的**有界乘子**：只在同档候选之间微调次序，不能把低分候选抬过
明显更强的。它解释「这一组最近发得怎么样」，不是「下一张卡必火」。
"""

from __future__ import annotations

from collections.abc import Sequence

#: 每条发布优先取哪个时间桶的快照：越靠前越「成熟且可比」。
BUCKET_PREFERENCE: tuple[str, ...] = ("7D", "30D", "24H", "6H", "1H")

MIN_FACTOR = 0.85
MAX_FACTOR = 1.15
PRIOR_STRENGTH = 6.0
PRIOR_OUTCOME = 0.5


def bucket_rank(bucket: str) -> int:
    """时间桶的优先级（越小越优先）；不认识的桶排最后。"""
    try:
        return BUCKET_PREFERENCE.index(bucket)
    except ValueError:
        return len(BUCKET_PREFERENCE)


def performance_score(
    *,
    engagement_rate: float | None,
    completion_rate: float | None,
) -> float | None:
    """一张已发布卡的可比表现分：互动率优先，完读率兜底，都没有 → None。"""
    if engagement_rate is not None:
        return float(engagement_rate)
    if completion_rate is not None:
        return float(completion_rate)
    return None


def percentile_ranks(scores: Sequence[float]) -> list[float]:
    """每个值在整组里的 0–1 分位（并列取平均秩）。

    ``(低于我的个数 + 0.5 × 与我并列的个数) / 总数``：唯一一个样本 = 0.5（中位），
    不会因为「只有一篇」就把它当成最好。
    """
    total = len(scores)
    if total == 0:
        return []
    ranks: list[float] = []
    for score in scores:
        below = sum(1 for other in scores if other < score)
        equal = sum(1 for other in scores if other == score)
        ranks.append((below + 0.5 * equal) / total)
    return ranks


def shrunk_outcome(outcomes: Sequence[float]) -> float:
    """组内平均分位按 Beta 先验收缩（先验 0.5，强度 6）。无样本 → 0.5。"""
    if not outcomes:
        return PRIOR_OUTCOME
    count = len(outcomes)
    mean = sum(outcomes) / count
    return (mean * count + PRIOR_OUTCOME * PRIOR_STRENGTH) / (count + PRIOR_STRENGTH)


def factor_for(outcome: float) -> float:
    """0–1 分位 → 0.85–1.15 的乘性系数（有界，四位小数）。"""
    clamped = min(1.0, max(0.0, outcome))
    return round(MIN_FACTOR + (MAX_FACTOR - MIN_FACTOR) * clamped, 4)
