"""事件粒度线索：归并、判定校验、两条排序的口径。

这组测试守的是三个具体的回归点，每一个都对应一次线上错误：

1. **同故事必须并、不同故事不能并。** 回退掉簇表之后，「5 家媒体报道同一件事」
   这个信号只能靠标题相似度在读取时恢复；阈值一旦放宽，同栏目两篇文章会被并成一条。
2. **证据必须是原文子串。** 上一轮实测里 10 条引文有 1 条是模型把英文报道
   翻译成的「原文」，靠人工才发现。这里把校验写成断言。
3. **匹配线挑选候选不能按热度。** 按热度挑人，最热的一批全是时政，判完 30 条
   30 条 none —— 这是实际发生过的结果，不是假设。

不需要模型的部分全部跑纯函数；需要模型的地方给一个假 provider。
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from xing.agents.provider import LlmResponse
from xing.services import brief_service, lead_service


def _event(title: str, *, hours_ago: float = 1.0, heat_rank: int | None = None,
           summary: str | None = None, feed_kind: str | None = None) -> Any:
    moment = datetime.now(UTC) - timedelta(hours=hours_ago)
    return SimpleNamespace(
        id=uuid4(),
        workspace_id=uuid4(),
        title=title,
        summary=summary,
        full_text=None,
        url="https://example.test/a",
        discovered_at=moment,
        source_published_at=moment,
        rss_source_id=uuid4(),
        feed_kind=feed_kind,
        heat_rank=heat_rank,
    )


def _source(name: str, *, category: str | None = None, feed_kind: str = "ARTICLE") -> Any:
    return SimpleNamespace(name=name, category=category, feed_kind=feed_kind, source_platform="RSS")


# ---------------------------------------------------------------- 归并


def test_same_title_from_different_outlets_is_grouped() -> None:
    """同一标题换个标点、加个栏目前缀，必须并成一条。"""
    rows = [
        (_event("离职四个月，前公司要我配合说明交接问题"), _source("甲")),
        (_event("【独家】离职四个月 前公司要我配合说明交接问题"), _source("乙")),
        (_event("离职四个月，前公司要我配合说明交接问题！！"), _source("丙")),
    ]
    groups = lead_service.build_groups(rows)
    assert len(groups) == 1
    assert groups[0].source_count == 3


def test_prefixed_reprint_is_grouped_by_containment() -> None:
    """转载常在本站标题前加一段，二元组被前缀稀释，靠包含关系并。"""
    rows = [
        (_event("付费AI短剧"), _source("甲")),
        (_event("广电支持平台做付费AI短剧"), _source("乙")),
    ]
    groups = lead_service.build_groups(rows)
    assert len(groups) == 1
    assert groups[0].source_count == 2


def test_heavily_rewritten_reprint_stays_separate() -> None:
    """改写幅度大的转载并不到一起 —— 这是事件粒度换掉簇表后的已知代价。

    真值仍在库里（两条都在），只是被当成两件事各占一个位次。
    要做到语义级归并必须引入向量或簇表，那是另一个决定，不该偷偷塞进读取路径。
    """
    rows = [
        (_event("离职四个月，前公司要我配合说明交接问题"), _source("甲")),
        (_event("离职4个月 前公司要求配合说明交接"), _source("乙")),
    ]
    assert len(lead_service.build_groups(rows)) == 2


def test_unrelated_stories_stay_separate() -> None:
    rows = [
        (_event("纽约地铁中国公民遇害案嫌疑人被控谋杀"), _source("甲")),
        (_event("我妈用我的脸招生收钱，欠款却要我自己赔"), _source("乙")),
    ]
    groups = lead_service.build_groups(rows)
    assert len(groups) == 2


def test_page_header_titles_are_filtered_before_grouping() -> None:
    # 版面头是版次不是标题：「01版 - 习近平将赴…」这类条目判不了也读不了。
    assert lead_service._PAGE_HEADER.match("01版 - 习近平将赴美国出席峰会")
    assert not lead_service._PAGE_HEADER.match("离职四个月，前公司要我配合说明交接")


# ---------------------------------------------------------------- 排序口径


def test_social_is_amplifier_not_addend() -> None:
    """5 家媒体转载（无社媒）必须压过一条单源热搜。"""
    wide = lead_service.StoryGroup(
        representative=_event("多源报道的一件事", hours_ago=2),
        members=[],
        weights=[0.6] * 5,
        social=0.0,
    )
    single_hot = lead_service.StoryGroup(
        representative=_event("单源热搜", hours_ago=2),
        members=[],
        weights=[0.5],
        social=1.0,
    )
    now = datetime.now(UTC)
    assert lead_service._heat(wide, now) > lead_service._heat(single_hot, now)


def test_match_pool_prefers_term_hits_over_heat() -> None:
    """按题材词挑人，而不是按热度挑人。"""
    brief = brief_service.WorkspaceBrief(
        version="t",
        identity="第一人称写具体小事",
        pillars=[
            {
                "id": "p1",
                "name": "日常现场",
                "share": 0.3,
                "must_have": [],
                "must_not": [],
                "example_angles": [],
                "content_terms": ["地铁", "体检"],
            }
        ],
        guards=[],
        title_rules={"max_chars": 12},
    )
    hot_political = lead_service.StoryGroup(
        representative=_event("习近平将赴美国出席二十国集团领导人峰会", summary="时政"),
        members=[],
        weights=[0.6] * 8,
        social=1.0,
        heat=1.0,
    )
    quiet_relevant = lead_service.StoryGroup(
        representative=_event("体检报告上的箭头，让我第一次不敢看"), 
        members=[],
        weights=[0.6],
        social=0.0,
        heat=0.3,
    )
    picked = lead_service.match_pool([hot_political, quiet_relevant], brief, cap=1, fill=1)
    assert picked == [quiet_relevant]


# ---------------------------------------------------------------- 证据与标题


def test_evidence_must_be_verbatim_substring() -> None:
    title = "离职四个月，前公司告诉我交接有遗留问题"
    summary = "我把交接确认单投到大屏幕，会议室安静了"
    ok = lead_service._pick_evidence(
        "会议室安静了", title=title, summary=summary, preferred="summary"
    )
    assert ok == ("会议室安静了", "summary")

    # 模型把中文报道「翻译」成一句英文再当原文 —— 这一条必须过不了校验。
    bad = lead_service._pick_evidence(
        "The meeting room fell silent", title=title, summary=summary, preferred="summary"
    )
    assert bad is None


def test_evidence_is_trimmed_but_still_a_substring() -> None:
    summary = "我把交接确认单投到大屏幕，会议室安静了。" * 10
    shortened, _field = lead_service._pick_evidence(
        summary, title="x", summary=summary, preferred="summary"
    )
    assert len(shortened) <= 80
    assert shortened in summary


def test_headline_rejects_forbidden_and_overlong() -> None:
    brief = brief_service.WorkspaceBrief(
        version="t",
        identity="x",
        pillars=[],
        guards=[],
        title_rules={"max_chars": 12, "forbid": ["问号", "感叹号"]},
    )
    assert lead_service._clean_headline("离职后前司甩锅", brief) == "离职后前司甩锅"
    assert lead_service._clean_headline("这到底是谁的问号", brief) is None
    assert lead_service._clean_headline("超" * 40, brief) is None


# ---------------------------------------------------------------- 判据编译


def test_merge_pillars_keeps_config_share_and_falls_back() -> None:
    config_pillars = [
        {"name": "日常现场", "share": 0.3, "rule": "必须有一个具体到能拍照的画面。不写探店。"}, 
        {"name": "旧事", "share": 0.08, "rule": "写记忆里的具体物件，不写乡愁。"},
    ]
    model_pillars = [
        {
            "id": "p1",
            "name": "日常现场",
            "share": 0.99,  # 模型给的比例必须被忽略
            "must_have": ["有一个可指认的场景"],
            "must_not": ["宏大议题综述"],
            "example_angles": ["体检报告上的箭头"],
            "content_terms": ["地铁", "体检"],
        }
    ]
    merged = brief_service._merge_pillars(config_pillars, model_pillars)
    assert merged[0]["share"] == 0.3
    assert merged[0]["must_have"] == ["有一个可指认的场景"]
    # 模型漏掉的栏目要走规则兜底，不能整条消失。
    assert merged[1]["name"] == "旧事"
    assert merged[1]["must_have"]


def test_fingerprint_changes_when_config_changes() -> None:
    first = brief_service._fingerprint({"pillars": [{"name": "吃", "share": 0.15}]})
    second = brief_service._fingerprint({"pillars": [{"name": "吃", "share": 0.2}]})
    assert first != second
    assert first == brief_service._fingerprint({"pillars": [{"name": "吃", "share": 0.15}]})


# ---------------------------------------------------------------- 判定（假 provider）


class _FakeProvider:
    name = "fake"

    def __init__(self, payload: str) -> None:
        self.payload = payload
        self.calls = 0

    async def complete(self, **_: Any) -> LlmResponse:
        self.calls += 1
        return LlmResponse(text=self.payload, input_tokens=1, output_tokens=1, model="fake")


def _patch_runtime_model(monkeypatch: pytest.MonkeyPatch, payload: str) -> None:
    async def fake_begin_step(_run_id: Any) -> int:
        return 1

    async def fake_call_model(_run_id: Any, **_: Any) -> LlmResponse:
        return LlmResponse(text=payload, input_tokens=1, output_tokens=1, model="fake")

    monkeypatch.setattr(lead_service.runtime, "begin_step", fake_begin_step)
    monkeypatch.setattr(lead_service.runtime, "call_model", fake_call_model)


@pytest.fixture
def brief() -> Any:
    return brief_service.WorkspaceBrief(
        version="t-brief",
        identity="第一人称，写具体小事。",
        pillars=[
            {
                "id": "p1",
                "name": "日常现场",
                "share": 0.3,
                "must_have": ["有一个可指认的场景"],
                "must_not": ["宏大议题"],
                "example_angles": [],
                "content_terms": ["地铁"],
            }
        ],
        guards=["政治与社会敏感话题不做评论"],
        title_rules={"max_chars": 12, "forbid": ["问号"]},
    )


@pytest.mark.asyncio
async def test_judge_one_drops_unverifiable_evidence(
    monkeypatch: pytest.MonkeyPatch, brief: Any
) -> None:
    payload = (
        '{"tier":"topic","pillar_id":"p1","headline":"投屏自证","angle":"写边界",'
        '"evidence":"原文里没有这句话","evidence_field":"summary","confidence":0.9}'
    )
    _patch_runtime_model(monkeypatch, payload)
    event = _event("离职四个月", summary="我把交接确认单投到大屏幕")

    verdicts = await lead_service._judge_one(brief, event, asyncio.Semaphore(1), uuid4())
    assert verdicts == []


@pytest.mark.asyncio
async def test_judge_one_keeps_verifiable_verdict(
    monkeypatch: pytest.MonkeyPatch, brief: Any
) -> None:
    payload = (
        '{"tier":"topic","pillar_id":"p1","headline":"投屏自证","angle":"写边界",'
        '"evidence":"我把交接确认单投到大屏幕","evidence_field":"summary","confidence":0.8}'
    )
    _patch_runtime_model(monkeypatch, payload)
    event = _event("离职四个月", summary="我把交接确认单投到大屏幕")

    verdicts = await lead_service._judge_one(brief, event, asyncio.Semaphore(1), uuid4())
    assert len(verdicts) == 1
    verdict = verdicts[0]
    assert verdict.tier == "topic"
    assert verdict.pillar_name == "日常现场"
    assert verdict.evidence == "我把交接确认单投到大屏幕"
    assert verdict.clue_index == 0


@pytest.mark.asyncio
async def test_judge_one_rejects_unknown_pillar(
    monkeypatch: pytest.MonkeyPatch, brief: Any
) -> None:
    payload = (
        '{"tier":"topic","pillar_id":"p9","headline":"投屏自证","angle":"写边界",'
        '"evidence":"我把交接确认单投到大屏幕","evidence_field":"summary","confidence":0.8}'
    )
    _patch_runtime_model(monkeypatch, payload)
    event = _event("离职四个月", summary="我把交接确认单投到大屏幕")

    verdicts = await lead_service._judge_one(brief, event, asyncio.Semaphore(1), uuid4())
    assert verdicts == []


@pytest.mark.asyncio
async def test_judge_one_returns_multiple_clues_with_indexes(
    monkeypatch: pytest.MonkeyPatch, brief: Any
) -> None:
    payload = (
        '{"clues":['
        '{"tier":"topic","pillar_id":"p1","headline":"投屏自证","angle":"写边界",'
        '"evidence":"我把交接确认单投到大屏幕","evidence_field":"summary","confidence":0.9},'
        '{"tier":"material","pillar_id":"p1","headline":"离职交接","angle":"写流程",'
        '"evidence":"离职四个月","evidence_field":"title","confidence":0.6}'
        ']}'
    )
    _patch_runtime_model(monkeypatch, payload)
    event = _event("离职四个月", summary="我把交接确认单投到大屏幕")

    verdicts = await lead_service._judge_one(brief, event, asyncio.Semaphore(1), uuid4())
    assert [verdict.clue_index for verdict in verdicts] == [0, 1]
    assert [verdict.tier for verdict in verdicts] == ["topic", "material"]


def test_momentum_modulates_heat_but_not_without_data() -> None:
    """势头是乘性修正：0.5 持平，>0.5 放大，<0.5 压低。"""
    representative = _event("一条普通线索", hours_ago=2)
    now = datetime.now(UTC)
    baseline = lead_service._heat(
        lead_service.StoryGroup(representative=representative, weights=[0.6], social=0.0), now
    )
    neutral = lead_service._heat(
        lead_service.StoryGroup(
            representative=representative, weights=[0.6], social=0.0, momentum=0.5
        ),
        now,
    )
    surging = lead_service._heat(
        lead_service.StoryGroup(
            representative=representative, weights=[0.6], social=0.0, momentum=1.0
        ),
        now,
    )
    falling = lead_service._heat(
        lead_service.StoryGroup(
            representative=representative, weights=[0.6], social=0.0, momentum=0.1
        ),
        now,
    )
    assert neutral == baseline
    assert surging > baseline > falling
