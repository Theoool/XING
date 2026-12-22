"""Offline evaluation assets for LangGraph agents and legacy eval suites."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

GOLDEN_COUNT = 20
AGENT_NAMES = (
    "opinion",
    "scorer",
    "titles",
    "briefer",
    "researcher",
    "reviewer",
    "rewriter",
    "signal_miner",
    "idea_generator",
    "atom_extractor",
    "daily_digest",
    "memory_extractor",
    "voice",
    "expander",
    "deepener",
    "writer",
    "illustrator",
    "planner",
    "recipe",
    "orchestrator",
)
LEGACY_EVALS = (
    ("editorial", "scripts/eval/eval_run.py"),
    ("ai-tone", "scripts/eval/eval_ai_tone.py"),
    ("recommendations", "scripts/eval/eval_recommendations.py"),
    ("lead-matching", "scripts/eval/eval_lead_matching.py"),
    ("intent-router", "scripts/eval/eval_intent_router.py"),
)


@dataclass(frozen=True, slots=True)
class DatasetSpec:
    name: str
    agent: str
    split: str
    version: str
    source: str
    prompt_version: str
    examples: tuple[dict[str, Any], ...]

    @property
    def count(self) -> int:
        return len(self.examples)


def dataset_name(agent: str, *, split: str = "golden", version: str = "v1") -> str:
    # 规范：golden 带版本（xing/<agent>/golden@v1）；失败样本是长期滚动集合，
    # 用固定名 xing/<agent>/failing，不按版本切分。
    if split == "failing":
        return f"xing/{agent}/failing"
    return f"xing/{agent}/{split}@{version}"


def experiment_name(agent: str, prompt_version: str, *, day: datetime | None = None) -> str:
    stamp = (day or datetime.now(UTC)).strftime("%Y-%m-%d")
    return f"{agent}-{prompt_version}-{stamp}"


def _sample(agent: str, index: int) -> tuple[dict[str, Any], dict[str, Any]]:
    n = index + 1
    if agent == "opinion":
        stance = {
            "index": 1,
            "label": f"立场{n}",
            "camp": "SUPPORT",
            "claim": f"主张{n}",
            "audience": f"人群{n}",
            "quote": f"引文{n}",
        }
        candidate = {
            "index": 1,
            "id": f"c{n}",
            "title": f"候选{n}",
            "angle": "角度",
            "audience": f"人群{n}",
            "thesis": "论点",
            "stance_indexes": [1],
        }
        snapshot = {
            "stances": [stance],
            "candidates": [candidate],
            "coverage": {
                "doc_count": 1,
                "source_count": 1,
                "stance_count": 1,
                "camp_counts": {"SUPPORT": 1},
                "missing_camps": [],
                "source_mix": {"MEDIA": 1},
                "ugc_ratio": 0.0,
            },
        }
        return {"snapshot": snapshot}, {
            "verdicts": {
                "verdicts": [
                    {
                        "candidate_index": 1,
                        "verdict": "GROUNDED",
                        "audience_identified": True,
                        "overlap_with": [],
                        "reason": "有明确持有者",
                    }
                ],
                "missing_camps": [],
                "note": "",
            }
        }
    if agent == "scorer":
        return {
            "candidates": [
                {
                    "id": f"t{n}",
                    "title": f"选题{n}",
                    "brief": {
                        "angle": "角度",
                        "audience": "读者",
                        "thesis": "论点",
                        "why_now": "现在",
                    },
                }
            ],
            "strategy": {"positioning": "专业"},
        }, {"scores": [{"index": 1, "relevance": 0.8, "potential": 0.7, "reason": "与定位相符"}]}
    if agent == "titles":
        return {"title": f"原标题{n}", "body": f"正文{n}", "brief": "简报", "style": ""}, {
            "candidates": {
                "titles": [
                    {
                        "title": f"新标题{n}",
                        "style": "OPINION",
                        "promise": "提供判断",
                        "risk": "需要正文支撑",
                    }
                ],
                "recommended_index": 0,
                "summary": "摘要",
                "cover_copy": "封面",
            }
        }
    if agent == "briefer":
        return {
            "goal": f"写作目标{n}",
            "content_type": "ARTICLE",
            "instruction": "",
            "context": "背景",
            "evidence": "证据",
        }, {
            "brief": {
                "working_title": f"工作标题{n}",
                "goal": "目标",
                "audience": "读者",
                "audience_state": "已知",
                "angle": "角度",
                "thesis": "论点",
                "keywords": ["关键词"],
                "title_options": ["标题"],
                "hook": "钩子",
                "outline": [
                    {
                        "heading": "一",
                        "purpose": "问题",
                        "key_points": ["点"],
                        "evidence_refs": [1],
                        "est_chars": 300,
                    },
                    {
                        "heading": "二",
                        "purpose": "问题",
                        "key_points": ["点"],
                        "evidence_refs": [],
                        "est_chars": 300,
                    },
                    {
                        "heading": "三",
                        "purpose": "问题",
                        "key_points": ["点"],
                        "evidence_refs": [],
                        "est_chars": 300,
                    },
                ],
                "story_beats": [],
                "style": "清晰",
                "cta": "",
                "risks": [],
                "evidence_gaps": [],
            }
        }
    if agent == "researcher":
        return {"brief": f"调研问题{n}"}, {
            "result": {"summary": "事实摘要", "keywords": ["关键词"], "source_notes": ["来源"]}
        }
    if agent == "reviewer":
        return {"pack": f"审核要点{n}"}, {
            "verdict": {
                "verdict": "PASS",
                "score": 85,
                "issues": [],
                "title_promise_ok": True,
                "title_promise_note": "",
            }
        }
    if agent == "rewriter":
        return {
            "mode": "content",
            "position": "整篇",
            "instruction": f"指令{n}",
            "brief": "简报",
            "style": "",
            "evidence": "",
            "body": f"原文{n}",
        }, {"draft": {"body": f"改写{n}"}}
    if agent == "signal_miner":
        return {"context": "会话", "atoms": f"原子材料{n}", "carry": ""}, {
            "batch": {"signals": [{"signal_type": "TENSION", "claim": "线索", "quotes": ["原文"]}]}
        }
    if agent == "idea_generator":
        return {"context": "会话", "signals": f"信号{n}", "rejected": "", "carry": ""}, {
            "batch": {
                "ideas": [
                    {
                        "idea_type": "CONTRAST",
                        "title": "题目",
                        "one_liner": "一句话",
                        "thesis": "论点",
                        "angle": "角度",
                        "why_now": "现在",
                        "why_you": "你写过",
                        "audience": "读者",
                        "format": "文章",
                        "evidence": [{"signal_id": "S1", "quote": "原文"}],
                        "asset_gap": "",
                        "differentiation": "差异",
                        "risk": "风险",
                        "first_step": "第一步",
                        "title_options": ["题目"],
                        "risk_score": 50,
                        "effort_score": 50,
                    }
                ]
            }
        }
    if agent == "atom_extractor":
        return {"header": f"标题{n}", "body": "原文 stubxx"}, {
            "batch": {"atoms": [{"kind": "OPINION", "statement": "判断", "quote": "stubxx"}]}
        }
    if agent == "daily_digest":
        return {"events": f"活动{n}"}, {
            "draft": {"summary_md": "今日完成一项工作。", "open_loops": []}
        }
    if agent == "memory_extractor":
        return {"events": f"活动{n}"}, {
            "batch": {
                "items": [
                    {
                        "kind": "FACT",
                        "title": "事实",
                        "content": "用户完成了工作。",
                        "importance": 3,
                        "confidence": 0.8,
                    }
                ]
            }
        }
    if agent == "voice":
        return {"fingerprint": f"指标{n}", "events": "改前 → 改后"}, {
            "rules": {
                "tone": "直接",
                "habits": ["先给结论"],
                "banned": ["赋能"],
                "avoid_patterns": ["不要堆形容词"],
            }
        }
    if agent == "writer":
        return (
            {
                "input": {"brief": f"写一篇关于取舍的短文（{n}）", "content_type": "ARTICLE"},
                "recent_works": [],
            },
            {
                "draft": f"草稿正文{n}",
                "result": {"content_id": f"content-{n}", "version_number": 1},
            },
        )
    if agent == "illustrator":
        return (
            {
                "input": {"content_id": f"content-{n}", "version_number": 1, "max_inline": 3},
                "slot_id": f"slot-{n}",
            },
            {
                "plan": {"slots": [{"role": "COVER", "purpose": "开场画面"}]},
                "slot_count": 1,
                "used_fallback": False,
            },
        )
    if agent == "planner":
        return (
            {"goal": f"围绕选题 {n} 出一个内容计划"},
            {
                "task_ids": [f"task-{n}-brief"],
                "plan": [{"step": "write", "task_type": "write_content"}],
            },
        )
    if agent == "recipe":
        return (
            {"recipe_key": "variant.post", "input": {"source_asset_id": f"asset-{n}"}},
            {"status": "SUCCEEDED", "step_count": 2, "output": {"text": f"配方输出{n}"}},
        )
    if agent == "orchestrator":
        return (
            {"query": f"最近有哪些值得写的选题（{n}）", "intent": "LOOKUP", "allow_write": False},
            {"answer": f"这是第 {n} 条回答", "citations": []},
        )
    if agent == "expander":
        return {"seed_type": "direction", "direction": f"方向{n}", "count": 3}, {
            "topic_ids": [f"topic-{n}"],
            "stance_count": 3,
            "missing_camps": [],
        }
    return {"topic_id": f"topic-{n}"}, {
        "stage": "DEEPENED",
        "evidence_count": 1,
        "write_task_id": f"w-{n}",
    }


def _examples(
    spec_name: str, agent: str, *, count: int, legacy: str | None = None
) -> tuple[dict[str, Any], ...]:
    rows: list[dict[str, Any]] = []
    for index in range(count):
        inputs, outputs = _sample(agent, index)
        metadata: dict[str, Any] = {
            "agent": agent,
            "prompt_version": "v1",
            "split": "golden",
            "case_id": f"{agent}-{index + 1:03d}",
        }
        if legacy:
            metadata["legacy_eval"] = legacy
        rows.append({"inputs": inputs, "outputs": outputs, "metadata": metadata})
    return tuple(rows)


def all_dataset_specs() -> tuple[DatasetSpec, ...]:
    specs = [
        DatasetSpec(
            name=dataset_name(agent),
            agent=agent,
            split="golden",
            version="v1",
            source="local-catalog",
            prompt_version="v1",
            examples=_examples(agent, agent, count=GOLDEN_COUNT),
        )
        for agent in AGENT_NAMES
    ]
    for agent, script in LEGACY_EVALS:
        specs.append(
            DatasetSpec(
                name=dataset_name(agent),
                agent=agent,
                split="golden",
                version="v1",
                source=script,
                prompt_version="v1",
                examples=_examples(f"legacy:{agent}", agent, count=3, legacy=script),
            )
        )
    return tuple(specs)


def validate_catalog(root: Path | None = None) -> list[str]:
    """离线门禁：校验命名、唯一性、数量与每条 example 的结构。"""
    del root
    issues: list[str] = []
    seen: set[str] = set()
    specs = all_dataset_specs()
    for spec in specs:
        if spec.name in seen:
            issues.append(f"dataset 重复: {spec.name}")
        seen.add(spec.name)
        if not spec.name.startswith("xing/") or "@v" not in spec.name:
            issues.append(f"dataset 命名不合规: {spec.name}")
        minimum = GOLDEN_COUNT if spec.source == "local-catalog" else 1
        if spec.count < minimum:
            issues.append(f"{spec.name}: example 数 {spec.count} < {minimum}")
        for index, row in enumerate(spec.examples):
            if not isinstance(row.get("inputs"), dict) or not isinstance(row.get("outputs"), dict):
                issues.append(f"{spec.name}[{index}]: inputs/outputs 必须是对象")
            metadata = row.get("metadata")
            if not isinstance(metadata, dict) or not metadata.get("case_id"):
                issues.append(f"{spec.name}[{index}]: metadata.case_id 缺失")
    for required in AGENT_NAMES:
        if dataset_name(required) not in seen:
            issues.append(f"缺少 agent golden set: {dataset_name(required)}")
    return issues


__all__ = [
    "AGENT_NAMES",
    "DatasetSpec",
    "GOLDEN_COUNT",
    "LEGACY_EVALS",
    "all_dataset_specs",
    "dataset_name",
    "experiment_name",
    "validate_catalog",
]
