from __future__ import annotations

from xing.prompts.recipes import render_prompt
from xing.schemas.viral import ViralDraftDoc
from xing.viral.handler import _attach_creator_context, _validate_viral_draft


def test_viral_angle_prompt_reads_strategy_and_voice() -> None:
    prompt = render_prompt("viral.angle", version=2)
    assert "INPUT.strategy" in prompt
    assert "INPUT.voice" in prompt
    assert "账号契合度" in prompt
    assert "与战略冲突的玩法不得给高分" in prompt


def test_viral_draft_prompt_has_creator_priority_and_voice() -> None:
    prompt = render_prompt("viral.draft", version=2)
    assert "事实纪律 > 账号定位与读者价值 > 作者声音" in prompt
    assert "INPUT.strategy" in prompt
    assert "INPUT.voice" in prompt
    assert "不强行升华" in prompt
    assert "INPUT.instruction" in prompt


def test_attach_creator_context_only_adds_non_empty_fields() -> None:
    payload: dict[str, object] = {"platform": "wechat"}
    assert _attach_creator_context(payload, "定位：写日常", "") is payload
    assert payload["strategy"] == "定位：写日常"
    assert "voice" not in payload

    payload2: dict[str, object] = {}
    _attach_creator_context(payload2, "", "【硬约束】不喊口号")
    assert "strategy" not in payload2
    assert payload2["voice"] == "【硬约束】不喊口号"


def _draft(body: str, *, copied: bool = True, new_angle: bool = True) -> ViralDraftDoc:
    return ViralDraftDoc(
        title="把早晨还给自己",
        hook="一个不再赶路的早晨。",
        body=body,
        structure=["钩子", "场景", "回到判断"],
        originality_check={
            "rewritten_not_copied": copied,
            "new_angle_added": new_angle,
            "no_fabricated_facts": True,
        },
    )


def test_viral_draft_guard_accepts_original_draft_and_reports_metrics() -> None:
    source = (
        "原文写了收藏夹里的几百个方法和一系列执行步骤，"
        "却没有解释为什么收藏本身让人误以为在进步。"
    )
    draft = _draft(
        "我关掉收藏夹以后，才发现真正难的是第二天早上愿不愿意坐下来。方法没有少，"
        "少的是一个不再替自己做决定的瞬间。"
    )
    report, failure = _validate_viral_draft(draft, source_body=source)
    assert failure is None
    assert report["reuse"]["level"] != "COPY"
    assert isinstance(report["slop"]["score"], int)
    assert report["structure_beats"] == 3
    assert report["originality_check"]["rewritten_not_copied"] is True


def test_viral_draft_guard_rejects_copy_and_failed_self_check() -> None:
    source = (
        "原文写了收藏夹里的几百个方法和一系列执行步骤，"
        "却没有解释为什么收藏本身让人误以为在进步。"
    )
    copied_report, copied_failure = _validate_viral_draft(_draft(source), source_body=source)
    assert copied_report["reuse"]["level"] == "COPY"
    assert copied_failure is not None and "连续相同" in copied_failure

    _, self_check_failure = _validate_viral_draft(
        _draft("这是一篇重新写过、角度也不同的原创正文。", copied=False, new_angle=True),
        source_body=source,
    )
    assert self_check_failure is not None
    assert "rewritten_not_copied" in self_check_failure

