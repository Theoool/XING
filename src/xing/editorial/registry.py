"""阶段注册表：阶段 → 任务类型 → 门禁 → 下一阶段。

一处声明，三处引用（service 执行、control 决策、测试断言）。以前阶段顺序
写在 deepener / creative_service / article_draft_service 三处，改一处漏两处。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class StageSpec:
    name: str
    task_type: str | None
    gate: str | None
    next: str | None
    label: str


STAGES: dict[str, StageSpec] = {
    # 研究：一个任务，三个逻辑门禁（G2 计划 / G3 证据 / G4 论点都由它产出）。
    "research": StageSpec("research", "deepen_topic", "G3", "draft", "研究取证"),
    "draft": StageSpec("draft", "write_content", "G6", "review", "写作"),
    "review": StageSpec("review", "review_content", "G7", "human", "评审"),
    "revise": StageSpec("revise", "rewrite_content", "G6", "review", "修订"),
    "human": StageSpec("human", None, None, "done", "人工终审"),
    "done": StageSpec("done", None, None, None, "完成"),
}

#: 入口 → 起始阶段。选题链从研究开始；已有稿件直接评审。
FIRST_STAGE: dict[str, str] = {"TOPIC": "research", "CONTENT": "review"}

__all__ = ["FIRST_STAGE", "STAGES", "StageSpec"]
