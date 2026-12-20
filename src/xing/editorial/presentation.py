"""Editorial run 的展示派生值。

阶段进度和「下一步」文案同时被作品列表与今天页使用。放在纯领域层，
让两个入口共享同一套口径，不依赖数据库或 FastAPI。
"""

from __future__ import annotations

from xing.editorial.registry import STAGES


def stage_label(stage: str) -> str:
    spec = STAGES.get(stage)
    return spec.label if spec is not None else stage


def progress(*, status: str, stage: str) -> float:
    if status == "PASSED" or stage == "done":
        return 1.0
    if stage == "human":
        return 0.88
    if stage in ("review", "revise"):
        return 0.68
    if stage == "draft":
        return 0.42
    return 0.18


def next_label(*, status: str, stage: str) -> str:
    if status == "PASSED" or stage == "done":
        return "查看成稿"
    if status == "WAITING_HUMAN":
        return "去终审"
    if status == "FAILED":
        return "处理失败"
    if status == "CANCELLED":
        return "重新开始"
    if stage == "research":
        return "查看调研"
    if stage == "draft":
        return "查看写作"
    if stage in ("review", "revise"):
        return "查看评审"
    return "继续创作"


__all__ = ["next_label", "progress", "stage_label"]
