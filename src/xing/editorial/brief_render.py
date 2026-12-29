"""把结构化 brief 渲染成写作者读的那段话（原 ``agents/deepener.render_brief``）。"""

from __future__ import annotations

from typing import Any


def render_brief(title: str, brief: dict[str, Any]) -> str:
    """把结构化 brief 渲染成写作者读的那段话。

    渲染而不是把 JSON 塞给模型：写作者需要的是「写什么」，不是「字段名是什么」。
    JSON 会让它开始复述键名，而 outline 的层级关系反而丢了。
    """
    lines = [f"标题：{title}"]
    for key, label in (
        ("angle", "切入角度"),
        ("audience", "目标读者"),
        ("thesis", "核心论点"),
        ("differentiator", "与同类内容的不同"),
        ("why_now", "为什么现在写"),
    ):
        value = str(brief.get(key) or "").strip()
        if value:
            lines.append(f"{label}：{value}")

    outline = [str(item).strip() for item in brief.get("outline") or [] if str(item).strip()]
    if outline:
        lines.append(
            "几个可能的切入点（只是参考，不必逐条回答、也不必按这个顺序；"
            "哪条撑不起来就跳过，可以自己另找切口）："
        )
        lines.extend(f"- {item}" for item in outline)

    counterpoints = [
        str(item).strip() for item in brief.get("counterpoints") or [] if str(item).strip()
    ]
    if counterpoints:
        lines.append("可供回应的反例：")
        lines.extend(f"- {item}" for item in counterpoints)

    refs = brief.get("evidence_refs") or []
    if refs:
        lines.append(
            f"证据：系统会附上 {len(refs)} 条带编号的检索材料。"
            "只能用这些材料里的事实与数字；正文不要写 [编号] 这类引用标记；材料里没有的一律不写。"
        )
    return "\n".join(lines)


# ------------------------------------------------------------------ 取数


__all__ = ["render_brief"]
