"""视觉复核的纯函数测试（不调外部模型）。"""

from __future__ import annotations

from types import SimpleNamespace

from xing.media.base import ImageSearchResult
from xing.media.vision import VisionResult, _extract_json
from xing.schemas.illustration import SlotDecision
from xing.worker.graph_illustrator_support import (
    InspectedWeb,
    _best_existing_fallback,
    _combined_score,
    _enforce_source_policy,
    _is_data_slot,
    _queries,
    _vision_allows,
)


def _result(**overrides) -> VisionResult:
    values = {
        "caption": "夜晚便利店门口，手里的关东煮冒着热气",
        "scene": "夜景 / 便利店 / 热食",
        "matches_brief": 0.82,
        "people_count": 0,
        "text_in_image": False,
        "watermark": False,
        "safety": "PASS",
        "composition": "横版，右侧留白",
        "reason": "主体与槽位一致",
        "model": "qwen3.8-max",
    }
    values.update(overrides)
    return VisionResult(**values)


def test_extract_json_handles_code_fence() -> None:
    parsed = _extract_json('```json\n{"caption":"厨房","matches_brief":0.9}\n```')
    assert parsed is not None
    assert parsed["caption"] == "厨房"


def test_vision_allows_rejects_watermark_and_text() -> None:
    assert _vision_allows(_result()) is True
    assert _vision_allows(_result(watermark=True)) is False
    assert _vision_allows(_result(text_in_image=True)) is False
    assert _vision_allows(_result(safety="BLOCK")) is False


def test_combined_score_weights_vision() -> None:
    assert _combined_score(0.8, _result(matches_brief=0.5)) == 0.68
    assert _combined_score(0.8, None) == 0.8


def test_source_policy_prefers_web_when_vision_is_good() -> None:
    slot = SimpleNamespace(source_preference="AUTO")
    web = [
        InspectedWeb(
            result=ImageSearchResult(
                provider="pexels",
                external_id="1",
                image_url="https://example.com/1.jpg",
                page_url=None,
                source_domain="pexels.com",
                title="office",
                author="a",
                width=1200,
                height=800,
                license_type="LICENSE_FREE",
            ),
            fetched=None,
            vision=_result(matches_brief=0.6),
        )
    ]
    decision = SlotDecision(action="GENERATE", score=0.5, reason="想要更完美")
    out = _enforce_source_policy(decision, slot, [], web)
    assert out.action == "USE_WEB"
    assert out.web_index == 0


def test_source_policy_allows_ai_when_web_is_weak() -> None:
    slot = SimpleNamespace(source_preference="AUTO")
    web = [
        InspectedWeb(
            result=ImageSearchResult(
                provider="pexels",
                external_id="1",
                image_url="https://example.com/1.jpg",
                page_url=None,
                source_domain="pexels.com",
                title="office",
                author="a",
                width=1200,
                height=800,
                license_type="LICENSE_FREE",
            ),
            fetched=None,
            vision=_result(matches_brief=0.3),
        )
    ]
    decision = SlotDecision(action="GENERATE", score=0.5, reason="都不够好")
    out = _enforce_source_policy(decision, slot, [], web)
    assert out.action == "GENERATE"


def test_data_slot_is_not_generated_as_photo() -> None:
    slot = SimpleNamespace(
        purpose="用 12.4% / 34% / 73% 三组数字做数据卡",
        search_brief="数据图表",
        visual_brief="柱状图，数据统计",
    )
    assert _is_data_slot(slot) is True


def test_ai_budget_fallback_uses_weak_web_instead_of_generating() -> None:
    slot = SimpleNamespace(source_preference="AUTO")
    web = [
        InspectedWeb(
            result=ImageSearchResult(
                provider="pexels",
                external_id="1",
                image_url="https://example.com/1.jpg",
                page_url=None,
                source_domain="pexels.com",
                title="convenience store",
                author="a",
                width=1200,
                height=800,
                license_type="LICENSE_FREE",
            ),
            fetched=None,
            vision=_result(matches_brief=0.4),
        )
    ]
    out = _best_existing_fallback(slot, [], web)
    assert out.action == "USE_WEB"
    assert out.score >= 0.35


def test_queries_prefers_search_brief() -> None:
    slot = SimpleNamespace(
        search_brief="铸铁锅里的红烧肉",
        search_queries=["braised pork cooking"],
        visual_brief="铸铁锅、热气、暖光、背景虚化、无文字",
    )
    queries = _queries(slot)
    assert queries[0] == "铸铁锅里的红烧肉"
    assert "braised pork cooking" in queries
