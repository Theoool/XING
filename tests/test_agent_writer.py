"""第一个真实 Agent（writer）的端到端测试。

验证的不是「文章写得好不好」—— stub provider 的文本是伪随机串。
要验证的是三件工程事实：

1. 一次任务执行在库里留下**完整可对上账**的痕迹：
   ``tasks`` / ``agent_runs`` / ``llm_calls`` / ``contents`` / ``content_versions``
2. 预算耗尽时**不留半成品**，且不进重试（确定性失败重试只是烧钱）
3. 同一任务重跑不会产出第二篇内容（幂等靠 ``metadata->>'task_id'``）
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.content.evidence import EvidenceLine
from xing.content.length import guide_for
from xing.core.config import settings
from xing.db.worker import dispose as dispose_worker
from xing.db.worker import privileged_worker_session
from xing.llm import direct as runtime
from xing.models.content import Content, ContentStatus, ContentVersion
from xing.models.runtime import AgentRun, AgentRunStatus, LlmCall
from xing.models.task import Task, TaskStatus
from xing.schemas.review import ReviewVerdict
from xing.worker import graph_review_support as reviewer
from xing.worker import graph_writer_support as writer
from xing.worker import handlers, runner
from xing.worker.context import TaskContext


@pytest.fixture(autouse=True)
async def _dispose_worker_engine():
    yield
    await dispose_worker()


@pytest.fixture
async def workspace():
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        user_id = (
            await conn.execute(
                text(
                    "insert into users (email, display_name) "
                    "values (:email, 'writer-test') returning id"
                ),
                {"email": f"writer-{uuid4()}@x.test"},
            )
        ).scalar_one()
        ws_id = (
            await conn.execute(
                text(
                    "insert into workspaces (name, created_by) "
                    "values ('writer-test', :uid) returning id"
                ),
                {"uid": user_id},
            )
        ).scalar_one()
        await conn.execute(
            text(
                "insert into workspace_members (workspace_id, user_id, role) "
                "values (:ws, :uid, 'OWNER')"
            ),
            {"ws": ws_id, "uid": user_id},
        )

    yield ws_id, user_id

    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": ws_id})
    await admin.dispose()


async def _add_task(ws: UUID, payload: dict[str, Any]) -> UUID:
    async with privileged_worker_session() as session:
        task = Task(
            workspace_id=ws,
            task_type="write_content",
            input=payload,
        )
        session.add(task)
        await session.commit()
        return task.id


async def _task(task_id: UUID) -> Task:
    async with privileged_worker_session() as session:
        return (await session.execute(select(Task).where(Task.id == task_id))).scalar_one()


async def _runs(task_id: UUID) -> list[AgentRun]:
    async with privileged_worker_session() as session:
        return list(
            (await session.execute(select(AgentRun).where(AgentRun.task_id == task_id)))
            .scalars()
            .all()
        )


async def _contents(ws: UUID) -> list[Content]:
    async with privileged_worker_session() as session:
        return list(
            (await session.execute(select(Content).where(Content.workspace_id == ws)))
            .scalars()
            .all()
        )


async def test_write_content_leaves_a_complete_audit_trail(workspace):
    ws, user_id = workspace
    task_id = await _add_task(
        ws,
        {
            "title": "为什么先做执行底座",
            "brief": "解释为什么 Agent 系统要先有可审计的执行层，再谈智能。",
        },
    )

    outcome = await runner.claim_and_run(worker_id="w1", workspace_id=ws)
    assert outcome is not None
    assert outcome.status == "SUCCEEDED", outcome

    task = await _task(task_id)
    assert task.status == TaskStatus.SUCCEEDED
    assert task.error is None
    content_id = UUID(task.output["content_id"])

    contents = await _contents(ws)
    assert len(contents) == 1
    assert contents[0].id == content_id
    assert contents[0].status == ContentStatus.DRAFT
    assert contents[0].current_version_number == 1
    # Agent 不是人：created_by 必须挂到真实用户（这里是 OWNER）
    assert contents[0].created_by == user_id

    async with privileged_worker_session() as session:
        version = (
            await session.execute(
                select(ContentVersion).where(ContentVersion.content_id == content_id)
            )
        ).scalar_one()
    assert version.version_number == 1
    assert version.body
    assert version.extra_metadata["task_id"] == str(task_id)

    runs = await _runs(task_id)
    assert len(runs) == 1
    run = runs[0]
    assert run.status == AgentRunStatus.SUCCEEDED
    assert run.agent_name == "writer"
    assert run.attempt == 1
    # stub 只回 60 字，必然低于 ARTICLE 的 1400 字下限 → review 会触发
    # rewrite_form 回炉（最多两轮），所以步数不再固定为 1。
    assert 1 <= run.step_count <= 6
    assert run.total_cost > 0
    assert run.reserved_cost == 0
    assert run.output["content_id"] == str(content_id)

    async with privileged_worker_session() as session:
        calls = list(
            (await session.execute(select(LlmCall).where(LlmCall.run_id == run.id))).scalars().all()
        )
    assert calls, "至少要有一条模型调用"
    assert calls[0].purpose == "generate"
    assert calls[0].response
    assert run.total_cost == sum(call.cost for call in calls)


async def test_budget_exhausted_leaves_no_partial_content(workspace):
    ws, _ = workspace
    task_id = await _add_task(
        ws,
        {"brief": "预算不够时不应该留下任何内容", "max_cost": "0.0001"},
    )

    outcome = await runner.claim_and_run(worker_id="w1", workspace_id=ws)
    assert outcome is not None
    # 确定性失败：直接终态，不进 RETRYING
    assert outcome.status == "FAILED", outcome

    task = await _task(task_id)
    assert task.status == TaskStatus.FAILED
    assert task.error is not None
    assert task.error["code"] == "BUDGET_EXCEEDED"
    assert task.retry_count == 0, "预算类失败不应消耗重试额度"

    assert await _contents(ws) == [], "超预算仍写出了内容，说明写入没有排在预算之后"

    runs = await _runs(task_id)
    assert len(runs) == 1
    assert runs[0].status == AgentRunStatus.FAILED
    assert runs[0].error is not None
    assert runs[0].error["code"] == "BUDGET_EXCEEDED"
    # 预留必须释放，否则这个 run 的余额被永久占住
    assert runs[0].reserved_cost == 0


async def test_rerun_of_same_task_reuses_the_draft(workspace):
    ws, _ = workspace
    task_id = await _add_task(
        ws, {"title": "重跑不应重复产出", "brief": "同一个任务执行两次只应留下一篇内容。"}
    )

    assert (await runner.claim_and_run(worker_id="w1", workspace_id=ws)).status == "SUCCEEDED"  # type: ignore[union-attr]

    # 模拟租约丢失后由新 worker 接管：handler 会被再跑一次
    fn = handlers.get_handler("write_content")
    assert fn is not None
    task = await _task(task_id)
    second = await fn(TaskContext.from_task(task))

    assert second["reused"] is True
    assert second["content_id"] == task.output["content_id"]

    contents = await _contents(ws)
    assert len(contents) == 1, f"重跑产出了重复内容: {[str(c.id) for c in contents]}"

    runs = await _runs(task_id)
    assert len(runs) == 1, "幂等命中不应再开一次 run（那会重复计费）"


def test_length_guide_follows_content_type():
    """篇幅档按类型走，不再是一刀切的 1600 tokens。

    默认写成文章：这个 Agent 的 prompt 就是公众号写作。之前的默认值是
    VIDEO_SCRIPT，于是文章按口播稿的体量写，成稿普遍 700~1100 字。
    """

    assert writer.length_guide("ARTICLE").floor == 1400
    assert writer.length_guide("VIDEO_SCRIPT").floor < writer.length_guide("ARTICLE").floor
    # 未知类型走中性档，不按文章标准硬套
    assert writer.length_guide("SOMETHING_NEW").floor == writer._FALLBACK_GUIDE.floor

    plain = SimpleNamespace(input={})
    assert writer._max_output_tokens(plain, "ARTICLE") == 4000
    assert writer._max_output_tokens(plain, "VIDEO_SCRIPT") == 1800
    # 显式要求仍然最优先：档位是默认值，不是硬规则
    explicit = SimpleNamespace(input={"max_output_tokens": 900})
    assert writer._max_output_tokens(explicit, "ARTICLE") == 900


def test_guide_for_applies_user_max_chars():
    short = guide_for("ARTICLE", 1000)
    assert short.ceiling == 1000
    assert short.target == 1000
    assert short.floor == 600
    assert short.max_tokens == 1600

    wide = guide_for("ARTICLE", 3000)
    assert wide.ceiling == 3000
    assert wide.target == 1800
    assert wide.floor == 1400


def test_reviewer_length_gate_catches_short_body():
    """篇幅机检：字数算得出来，不该交给 judge 估。

    低于下限 70% 直接 FAIL（没写完），介于 70%~下限之间只记 issue 扣分
    （收尾仓促，补一句就能交）—— 两者的返工方式不同。
    """
    short = reviewer.Snapshot(
        id=uuid4(),
        title="短稿",
        content_type="ARTICLE",
        status="DRAFT",
        body="只有一句话。" * 100,  # 600 字，远低于 1400
        meta={"length_floor": 1400},
    )
    verdict = reviewer._length_gate(
        ReviewVerdict(verdict="PASS", score=88, issues=[], title_promise_ok=True), short
    )
    assert verdict.verdict == "FAIL"
    assert verdict.score == 0
    assert any("篇幅不足" in item for item in verdict.issues)

    # 差一点：只扣分，不判死
    almost = reviewer.Snapshot(
        id=uuid4(),
        title="差一点",
        content_type="ARTICLE",
        status="DRAFT",
        body="字" * 1300,
        meta={"length_floor": 1400},
    )
    verdict = reviewer._length_gate(
        ReviewVerdict(verdict="PASS", score=88, issues=[], title_promise_ok=True), almost
    )
    assert verdict.verdict == "PASS"
    assert verdict.score == 80
    assert len(verdict.issues) == 1

    # 达标：原样返回，不追加 issue
    ok = reviewer.Snapshot(
        id=uuid4(),
        title="够长",
        content_type="ARTICLE",
        status="DRAFT",
        body="字" * 1500,
        meta={"length_floor": 1400},
    )
    verdict = reviewer._length_gate(
        ReviewVerdict(verdict="PASS", score=88, issues=[], title_promise_ok=True), ok
    )
    assert verdict.verdict == "PASS"
    assert verdict.score == 88
    assert verdict.issues == []

    # 老稿没有 metadata：退回按类型默认档，不因为缺字段就放行
    legacy = reviewer.Snapshot(
        id=uuid4(),
        title="老稿",
        content_type="ARTICLE",
        status="DRAFT",
        body="字" * 300,
        meta={},
    )
    assert (
        reviewer._length_gate(
            ReviewVerdict(verdict="PASS", score=80, issues=[], title_promise_ok=True), legacy
        ).verdict
        == "FAIL"
    )


def test_reviewer_length_gate_warns_instead_of_failing_on_overrun():
    """超出上限只扣分提醒，不判 FAIL。

    判 FAIL 会让流程陷入死循环：修订默认只改受影响段落，删段落不算「改写
    受影响段落」，字数永远降不下来，两轮之后只能落到人工。
    """
    long_body = reviewer.Snapshot(
        id=uuid4(),
        title="超长稿",
        content_type="ARTICLE",
        status="DRAFT",
        body="字" * 1600,
        meta={"length_floor": 1400, "length_ceiling": 1300},
    )
    verdict = reviewer._length_gate(
        ReviewVerdict(verdict="PASS", score=88, issues=[], title_promise_ok=True), long_body
    )
    assert verdict.verdict == "PASS"
    assert verdict.score == 80
    assert any("篇幅超出上限" in item for item in verdict.issues)


# ---------------------------------------------------------------- 语义保真


def test_research_summary_stays_out_of_writer_prompt():
    """上游调研摘要是模型凭 brief 写的先验，不是检索结果 —— 不再进正文 prompt。

    这条断言保护的是一个具体事故：``research_topic`` 不做检索，让模型凭 brief
    写 3-6 句「事实摘要」，写入 ``external_events`` 后再被写作阶段当成可引用事实。
    整条链上没有任何一环能追溯它。2026-12-27 审计后整段退出正文 prompt。
    """
    prompt = writer._build_prompt(
        title="远程办公的信任折扣",
        content_type="ARTICLE",
        brief="写一篇关于远程办公信任成本的文章。",
        research={"summary": "某研究显示远程团队效率下降 18%。", "keywords": ["远程", "信任"]},
        evidence=[],
    )
    assert "某研究显示远程团队效率下降 18%" not in prompt
    assert "上游调研摘要" not in prompt
    assert "可引用的事实" not in prompt


def test_grounding_marks_drafts_without_evidence_as_degraded():
    """只有完全没有证据才判 degraded；正文不再写引用编号，零锚点是常态。"""
    body = "这是一段没有任何引用的正文。" * 20
    chars = writer._body_chars(body)

    empty = writer._grounding(body=body, evidence=[], chars=chars)
    assert empty["evidence_count"] == 0
    assert empty["bandwidth"] == 0.0
    assert empty["degraded"] is True

    line = EvidenceLine(
        index=1,
        event_id=uuid4(),
        role="PRIMARY",
        title="来源",
        body="原文" * 60,
        source="https://example.com",
    )
    ignored = writer._grounding(body=body, evidence=[line], chars=chars)
    assert ignored["evidence_count"] == 1
    assert ignored["bandwidth"] > 0
    assert ignored["anchors"] == 0
    assert ignored["degraded"] is False

    cited = writer._grounding(body=body + "这一判断有依据[1]。", evidence=[line], chars=chars + 10)
    assert cited["anchors"] == 1
    assert cited["degraded"] is False


def test_grounding_flags_citation_out_of_range():
    """引用了不存在的编号比「没引用」更糟：它看起来有出处。"""
    line = EvidenceLine(
        index=1,
        event_id=uuid4(),
        role="PRIMARY",
        title="来源",
        body="原文" * 60,
        source="https://example.com",
    )
    body = "这一段引用了不存在的第二条[2]。"
    report = writer._grounding(body=body, evidence=[line], chars=writer._body_chars(body))
    assert report["citation_range_ok"] is False
    assert report["out_of_range"] == [2]


def _evidence_line(body: str) -> EvidenceLine:
    return EvidenceLine(
        index=1,
        event_id=uuid4(),
        role="PRIMARY",
        title="来源",
        body=body,
        source="https://example.com",
    )


async def test_attribution_ratio_counts_unsupported_paragraphs(monkeypatch):
    """两段里有一段找不到证据 → 0.5。只做机检，不判断写得好不好。"""
    monkeypatch.setattr(settings, "grounding_attribution", True)
    supported = (
        "人工智能在制造业的落地速度，其实取决于一线主管敢不敢为停机负责，而不是模型的参数规模。"
    )
    unrelated = (
        "这段讨论的是完全无关的话题，比如海边咖啡馆的座位安排，与季节客流变化之间的关系到底有多大。"
    )
    body = f"{supported}\n\n{unrelated}"
    evidence = [_evidence_line("人工智能落地慢，是因为一线主管不敢为停机负责。")]

    async def fake_embed(run_id, *, texts, step_no=0, provider=None):
        assert len(texts) == 3
        return [[1.0, 0.0], [0.0, 1.0], [1.0, 0.0]]

    monkeypatch.setattr(runtime, "embed_texts", fake_embed)
    ratio = await writer._attribute_paragraphs(run_id=uuid4(), body=body, evidence=evidence)
    assert ratio == 0.5


async def test_attribution_disabled_skips_embedding(monkeypatch):
    monkeypatch.setattr(settings, "grounding_attribution", False)
    called: list = []

    async def fake_embed(*args, **kwargs):
        called.append(True)
        return []

    monkeypatch.setattr(runtime, "embed_texts", fake_embed)
    ratio = await writer._attribute_paragraphs(
        run_id=uuid4(), body="一段足够长的正文。" * 10, evidence=[_evidence_line("原文" * 30)]
    )
    assert ratio is None
    assert called == []


async def test_attribution_embeds_in_batches(monkeypatch):
    """段落 + 证据一次超过 embedding_batch 时要分批，不能一把梭（供应商 400）。"""
    monkeypatch.setattr(settings, "grounding_attribution", True)
    monkeypatch.setattr(settings, "embedding_batch", 2)
    paragraph = "这是一段足够长的正文，用来触发段落归因。" * 3
    body = "\n\n".join([paragraph] * 3)
    evidence = [_evidence_line("原文" * 30)]
    calls: list[int] = []

    async def fake_embed(run_id, *, texts, step_no=0, provider=None):
        calls.append(len(texts))
        return [[1.0, 0.0] for _ in texts]

    monkeypatch.setattr(runtime, "embed_texts", fake_embed)
    ratio = await writer._attribute_paragraphs(run_id=uuid4(), body=body, evidence=evidence)
    assert calls == [2, 2]
    assert ratio == 0.0


async def test_attribution_failure_does_not_block_writing(monkeypatch):
    monkeypatch.setattr(settings, "grounding_attribution", True)

    async def boom(*args, **kwargs):
        raise RuntimeError("embedding down")

    monkeypatch.setattr(runtime, "embed_texts", boom)
    ratio = await writer._attribute_paragraphs(
        run_id=uuid4(), body="一段足够长的正文。" * 10, evidence=[_evidence_line("原文" * 30)]
    )
    assert ratio is None


def test_grounding_carries_unsupported_ratio():
    line = _evidence_line("原文" * 30)
    body = "这一段有依据[1]。" * 5
    report = writer._grounding(
        body=body,
        evidence=[line],
        chars=writer._body_chars(body),
        unsupported_ratio=0.5,
    )
    assert report["unsupported_ratio"] == 0.5
    assert "unsupported_ratio" in report
