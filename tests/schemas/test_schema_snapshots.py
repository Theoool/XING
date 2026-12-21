"""结构化输出契约的 JSON Schema 快照（规范 §15）。

schema 是模型输出与业务代码之间唯一的形状约定（规范 §5「形状只定义一次」）。
改字段名 / 类型 / 描述都必须让这个快照跟着变 —— 那意味着 prompt 的语义、
评测集和下游解析都要一起过一遍，不能悄悄漂。

更新方式：``XING_UPDATE_SNAPSHOTS=1 uv run pytest tests/schemas``。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from xing.graphs.smoke import SmokeAnswer
from xing.schemas.brief import BriefDoc, BriefDocDraft
from xing.schemas.creative import IdeaBatch, SignalBatch
from xing.schemas.deepener import DeepenResult, SearchPlan
from xing.schemas.digest import DigestDraft
from xing.schemas.expander import (
    GroundedCandidates,
    OpinionPlan,
    StanceSet,
)
from xing.schemas.knowledge import AtomBatch
from xing.schemas.memory import MemoryBatch
from xing.schemas.opinion import OpinionVerdicts
from xing.schemas.research import ResearchResult
from xing.schemas.review import ReviewVerdict
from xing.schemas.rewrite import RewriteDraft
from xing.schemas.scoring import TopicScores
from xing.schemas.titles import TitleCandidates
from xing.schemas.voice import VoiceRules

SNAPSHOTS = Path(__file__).with_name("__snapshots__")

#: schema 名 → (类, 快照文件)
CONTRACTS: dict[str, type[BaseModel]] = {
    "atom_batch": AtomBatch,
    "brief_doc": BriefDoc,
    "brief_doc_draft": BriefDocDraft,
    "deepen_result": DeepenResult,
    "digest_draft": DigestDraft,
    "grounded_candidates": GroundedCandidates,
    "idea_batch": IdeaBatch,
    "memory_batch": MemoryBatch,
    "opinion_plan": OpinionPlan,
    "opinion_verdicts": OpinionVerdicts,
    "research_result": ResearchResult,
    "review_verdict": ReviewVerdict,
    "rewrite_draft": RewriteDraft,
    "search_plan": SearchPlan,
    "signal_batch": SignalBatch,
    "smoke_answer": SmokeAnswer,
    "stance_set": StanceSet,
    "title_candidates": TitleCandidates,
    "topic_scores": TopicScores,
    "voice_rules": VoiceRules,
}


def _snapshot_path(name: str) -> Path:
    return SNAPSHOTS / f"{name}.json"


def _check(name: str, model: type[BaseModel]) -> None:
    schema: Any = model.model_json_schema()
    path = _snapshot_path(name)
    if os.environ.get("XING_UPDATE_SNAPSHOTS") == "1" or not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return
    expected = json.loads(path.read_text(encoding="utf-8"))
    assert schema == expected, (
        f"{name} 的 JSON Schema 变了。确认这是有意改动并同步 prompt / 评测后，"
        f"用 XING_UPDATE_SNAPSHOTS=1 uv run pytest tests/schemas 更新快照。"
    )


@pytest.mark.parametrize(("name", "model"), sorted(CONTRACTS.items()))
def test_schema_snapshot(name: str, model: type[BaseModel]) -> None:
    _check(name, model)
