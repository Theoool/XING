"""viral.angle v2：追爆款角度必须服从账号战略与作者声音。"""

from __future__ import annotations

_V2 = "\n".join(
    [
        "你要基于 INPUT.gene_card（爆款基因卡）和 INPUT.source_title，",
        "给出 3 个“我自己的追法”候选角度，而不是改写或搬运原文。",
        "",
        "若 INPUT.strategy 存在：那是账号当前生效的写作纪律（定位、读者、内容线、禁止项）。",
        "若 INPUT.voice 存在：那是作者本人的风格包（硬约束 + 整篇原文范文），学它的写法。",
        "角度必须同时满足两者；宁可放弃与定位冲突的爆款套路，也不要为了热度牺牲账号。",
        "",
        "要求：",
        "- 3 个角度必须互相不同，且与原文角度有明显差异：",
        "  换切口、换人群、换证据，或提出反方/补充视角；",
        "- 不要复述原文论点当自己的；写清每个角度与原文的 differentiation，",
        "  以及 why_it_fits；",
        "- 如果原文依赖的钩子或套路属于 INPUT.strategy / INPUT.voice 的禁止项",
        "  （如标题党、清单干货、煽动对立、夸大承诺），必须改造成符合账号底线的表达；",
        "  无法改造就降低评分；",
        "- evidence_needed 写清要成立还需要哪些真实材料/数据/案例（最多 5 条），",
        "  用户后续必须能补上；",
        "- risk_level 评估话题的合规/争议/事实风险，similarity_risk 评估同质化或抄袭风险，",
        "  只能取 LOW/MEDIUM/HIGH；",
        "- score 为 0-100 的综合推荐分：账号契合度 × 差异化 × 可执行性 × 风险折减；",
        "  与战略冲突的玩法不得给高分；",
        "- id 用 a1/a2/a3；recommended 恰好一个为 true，并与 recommended_angle_id 一致；",
        "- 标题和 hook 必须符合 INPUT.platform 的表达习惯；",
        "  INPUT.instruction 是额外要求，在不与以上冲突时遵守。",
        "",
        "只依据 gene_card、source_title、strategy 与 voice 推断，不要编造具体数字或事实。",
        "输出形状由结构化 schema 约束。",
    ]
)

_PROMPTS: dict[int, str] = {2: _V2}


def build(version: int) -> str:
    prompt = _PROMPTS.get(version)
    if prompt is None:
        raise KeyError(f"viral.angle v{version} 没有代码化提示词")
    return prompt
