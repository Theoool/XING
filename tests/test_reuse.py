"""母文复用检测的纯函数契约（不碰数据库、不调模型）。"""

from __future__ import annotations

from xing.style import reuse

SOURCE = (
    "签字不是技术判断，是责任转嫁。团队把责任分散到流程里，谁都可以说这不是我的决定。"
    "真正要改的是决策权：谁签字，谁就要能看见全部事实。"
    "\n\n## 流程怎样稀释责任\n\n"
    "流程越长，签字的人越多，负责的人越少。最后没有人能说清是谁拍的板。"
)


def test_short_paraphrase_is_ok() -> None:
    report = reuse.reuse_report(
        source=SOURCE,
        variant="一张审批单上五个签名，出事时却没有一个人认账。",
    )
    assert report["level"] == "OK"
    assert report["longest_common_run"] < reuse.REUSE_WARN_LIMIT


def test_copying_a_sentence_is_flagged_as_copy() -> None:
    copied = "团队把责任分散到流程里，谁都可以说这不是我的决定。最后没有一个人认账。"
    report = reuse.reuse_report(source=SOURCE, variant=copied)
    assert report["level"] == "COPY"
    assert report["longest_common_run"] >= reuse.REUSE_HARD_LIMIT
    assert report["longest_common_text"] in copied


def test_direct_quotation_is_not_counted_as_reuse() -> None:
    quoted = "“签字不是技术判断，是责任转嫁。”我把这句话贴在了会议室墙上。"
    report = reuse.reuse_report(source=SOURCE, variant=quoted)
    assert report["longest_common_run"] < reuse.REUSE_HARD_LIMIT


def test_reused_opening_and_heading_are_reported() -> None:
    report = reuse.reuse_report(source=SOURCE, variant=SOURCE)
    assert report["opening_reused"] is True
    assert report["headings_reused"] == ["流程怎样稀释责任"]
    assert report["level"] == "COPY"


def test_whitespace_does_not_hide_a_copy() -> None:
    spaced = "团队把责任 分散到流程里，\n谁都可以说 这不是我的决定。"
    assert reuse.longest_common_run(reuse.normalize(spaced), reuse.normalize(SOURCE))[0] >= 20
