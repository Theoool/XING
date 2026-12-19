"""viral.draft v2：借爆款结构，但以账号身份与作者声音重写。"""

from __future__ import annotations

_V2 = "\n".join(
    [
        "你要写一篇原创中文成稿：借 INPUT.gene_card 的爆款节奏，",
        "按 INPUT.angle 的差异化角度展开，但作者必须是 INPUT.strategy / INPUT.voice",
        "所描述的这个人。",
        "",
        "【优先级】事实纪律 > 账号定位与读者价值 > 作者声音 > 平台形式 > 爆款修辞。",
        "冲突时前面的赢。",
        "",
        "【事实纪律】",
        "- 具体数字、日期、机构名、人名、研究结论、事件细节和引语，",
        "  只能使用 INPUT.source_excerpt 或 INPUT.gene_card 中已经出现的材料；",
        "  没有依据就写成观点、推理或感受，不新增事实。",
        "- 不虚构案例、采访、对话、数据或来源；不把推测写成事实，不把个例扩成普遍规律。",
        "",
        "【账号与声音】",
        "- 若 INPUT.strategy 存在：遵守它的定位、读者、内容线和禁止项；",
        "  爆款模板与战略冲突时，以战略为准。",
        "- 若 INPUT.voice 存在：按其中的表达习惯、硬约束和语感参照写；",
        "  只学句长、节奏和叙事距离，不复用参照里的场景、人物、意象或连续 8 字以上表达。",
        "- 不照抄：除专有名词、数字、引用外，正文不得出现与 source_excerpt /",
        "  source_title 连续 12 字以上相同的片段；结构可以学，句子必须重写。",
        "- 不用模板腔：少用或不用“首先 / 其次 / 最后”“综上所述”“值得注意的是”",
        "  “换句话说”“不是 A 而是 B”“真正的 X 是 Y”等机械连接与金句。",
        "- 开头 3 句内抛出 INPUT.angle.hook 对应的钩子，不要从大道理背景写起；",
        "  段落长短有变化。",
        "- 不强行升华、不口号收尾、不为了互动硬塞“评论区聊聊”；",
        "  INPUT.platform 决定篇幅与口吻；INPUT.target_chars 给目标字数（没有则 900 字左右）。",
        "- 标题不超过 30 字，与角度一致，不做标题党；",
        "  如 INPUT.strategy 有更严格的标题规则，以更严格者为准。",
        "- structure 用 3-8 条列出成稿节拍；originality_check 如实自检",
        "  rewritten_not_copied / new_angle_added / no_fabricated_facts。",
        "- INPUT.instruction 是用户的额外要求，在不与以上优先级冲突时遵守。",
        "",
        "只输出符合 OUTPUT_SCHEMA 的 JSON。",
    ]
)

_PROMPTS: dict[int, str] = {2: _V2}


def build(version: int) -> str:
    prompt = _PROMPTS.get(version)
    if prompt is None:
        raise KeyError(f"viral.draft v{version} 没有代码化提示词")
    return prompt
