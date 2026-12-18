"""角度的确定性整理：id 去重、推荐标记对齐、按 id 选取。纯函数。"""

from __future__ import annotations

from typing import Any


def normalize_angles(
    angles: list[dict[str, Any]],
    recommended_id: str | None,
) -> tuple[list[dict[str, Any]], str]:
    """整理模型给出的角度列表，返回 ``(angles, recommended_angle_id)``。

    模型偶尔会给出重复/缺失的 id，或 ``recommended_angle_id`` 指针落空。
    这里不重写内容，只修结构：
    1. 缺失或重复的 id 改成 ``a{序号}``（并避开已用 id）；
    2. 若 ``recommended_id`` 不在列表里，依次回退到 ``recommended=True``、
       最高 ``score``、第一个角度；
    3. 统一重写每个角度的 ``recommended`` 布尔值，只保留一个 True。
    """
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for index, raw in enumerate(angles, start=1):
        item = dict(raw)
        raw_id = str(item.get("id") or "").strip()
        candidate = raw_id if raw_id and raw_id not in seen else f"a{index}"
        while candidate in seen:
            candidate = f"a{len(seen) + 1}"
        seen.add(candidate)
        item["id"] = candidate
        out.append(item)

    if not out:
        raise ValueError("angles 不能为空")

    valid_ids = {str(item["id"]) for item in out}
    chosen = (recommended_id or "").strip()
    if chosen not in valid_ids:
        chosen = next((str(item["id"]) for item in out if item.get("recommended")), "")
    if chosen not in valid_ids:
        chosen = str(max(out, key=lambda item: int(item.get("score") or 0))["id"])

    for item in out:
        item["recommended"] = str(item["id"]) == chosen
    return out, chosen


def pick_angle(
    angles: list[dict[str, Any]] | None,
    angle_id: str | None,
) -> dict[str, Any] | None:
    """按 id 取角度；``angle_id`` 为空时取 recommended，再退到第一个。"""
    items = list(angles or [])
    if not items:
        return None
    if angle_id:
        for item in items:
            if str(item.get("id")) == angle_id:
                return item
        return None
    for item in items:
        if item.get("recommended"):
            return item
    return items[0]


def angle_ids(angles: list[dict[str, Any]] | None) -> list[str]:
    return [str(item.get("id")) for item in (angles or []) if item.get("id")]


__all__ = ["angle_ids", "normalize_angles", "pick_angle"]
