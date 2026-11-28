"""按用途选模型：把「模型该多聪明」从全局常量变成一个决策表。

## 为什么需要它

改造前 ``runtime.call_model`` 里只有一行::

    mdl = model or settings.llm_model

于是「规划下一步做什么」和「这段输出是不是 JSON」共用同一个模型。这两件事
对判断力的要求差一个数量级，却付同样的单价。更糟的是 ``call_structured``
在输出不合法时会用 ``purpose=repair`` 再问一次 —— 用的还是同一个模型，
等于花两次钱买同一个答案。

## 为什么按「档位」而不是直接写模型名

``gpt-4o`` 这种字面量写进代码，换供应商时就得改代码。这里只声明用途属于哪一档，
档位解析到哪个模型由配置决定：

    用途（plan / generate / analyze / self_check / repair / tool_decision）
      → 档位（fast / smart）
      → 模型（llm_model_fast / llm_model_smart，均留空则退回 llm_model）

**两条都留空时，两个档位解析到同一个模型**，行为与改造前逐字节一致。
这不是偷懒：在没有第二个已核价的模型之前，分档只会让预算表里多一个
「价格是猜的」的条目，而价格猜错会让预留上界失效 —— 那是静默的错误。

所以启用分档的动作是：① 在 ``agents/pricing.py`` 补上新模型价格；
② 设 ``LLM_MODEL_FAST``（可选 ``LLM_MODEL_SMART``）。两件事都在配置里，
不碰代码。

## escalate / downgrade

``escalate`` 往上走一档：便宜模型输出不合法时，修复调用换贵的那档。
``downgrade`` 往下走一档：预算不够时先降档把这一步跑完，而不是交一个
「超预算」的失败 —— 在约束下完成，比报告约束有价值。
"""

from __future__ import annotations

from xing.core.config import settings
from xing.models.runtime import LlmPurpose

#: 档位，从便宜到贵。顺序即 escalate 的方向。
FAST = "fast"
SMART = "smart"
TIERS: tuple[str, ...] = (FAST, SMART)

#: 用途 → 档位。
#:
#: - ``PLAN`` 决定后面所有步骤，错一次全错。
#: - ``GENERATE`` 的产出就是产品本身，正文质量不能省。
#: - ``REPAIR`` 是「便宜模型写坏了」之后的那次补救，必须比它更聪明，
#:   否则这次调用只是把同一段错误再买一遍。
#: - ``ANALYZE`` / ``SELF_CHECK`` / ``TOOL_DECISION`` 是筛选与判定，
#:   错一次的代价是「多问一次」，不是「产出废掉」。
#:
#: 未列入的用途按 smart 处理：新加的用途宁可多花钱，也不该在没人验证过
#: 的情况下悄悄降级。
PURPOSE_TIERS: dict[str, str] = {
    LlmPurpose.PLAN: SMART,
    LlmPurpose.GENERATE: SMART,
    LlmPurpose.REPAIR: SMART,
    LlmPurpose.ANALYZE: FAST,
    LlmPurpose.SELF_CHECK: FAST,
    LlmPurpose.TOOL_DECISION: FAST,
}

DEFAULT_TIER = SMART


def smart_model() -> str:
    """需要判断力的调用用哪个模型。空配置 = 跟随 ``llm_model``。"""
    return settings.llm_model_smart or settings.llm_model


def fast_model() -> str:
    """机械性调用用哪个模型。空配置 = 跟随 smart。

    「跟随 smart」而不是「默认挑一个便宜的」：没配就等于没验过价，
    这里不做任何猜测。
    """
    return settings.llm_model_fast or smart_model()


def tier_for(purpose: str, *, escalate: int = 0) -> str:
    """用途对应的档位。``escalate`` 往上走，到顶就停在最贵那档。"""
    tier = PURPOSE_TIERS.get(purpose, DEFAULT_TIER)
    index = TIERS.index(tier) + max(0, escalate)
    return TIERS[min(index, len(TIERS) - 1)]


def model_for(purpose: str, *, escalate: int = 0) -> str:
    """这次调用该用哪个模型。"""
    return fast_model() if tier_for(purpose, escalate=escalate) == FAST else smart_model()


def downgrade(model: str) -> str | None:
    """预算不够时可以退到的更便宜模型。没有可退的档位时返回 ``None``。

    只在「当前就是 smart 档、且 fast 档确实是另一个模型」时成立。
    传进来一个不认识的模型名时返回 ``None`` —— 那可能是调用方显式指定的，
    替它换模型属于擅自改变行为。
    """
    fast = fast_model()
    if fast == smart_model() or model != smart_model():
        return None
    return fast


def table() -> dict[str, str]:
    """当前的档位 → 模型映射。启动日志与 ``/health`` 用，便于确认部署是否分档。"""
    return {FAST: fast_model(), SMART: smart_model()}


__all__ = [
    "DEFAULT_TIER",
    "FAST",
    "PURPOSE_TIERS",
    "SMART",
    "TIERS",
    "downgrade",
    "fast_model",
    "model_for",
    "smart_model",
    "table",
    "tier_for",
]
