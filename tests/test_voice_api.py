"""风格档案的 API + worker 闭环。

一条链路覆盖四件事：

1. 导入存量文章 → 自动排 ``derive_voice`` → 产出 v1 档案；
2. ``/voice/preview`` 能看见三段式提示词；
3. 改写 diff / 显式反馈落进 ``style_feedback_events``；
4. ``/voice/evaluate`` 用作者自己的包络给出分位数，而不是总分。

依赖 Postgres 与 ``xing_worker`` 角色，和其余 API 用例一样由 compose 提供。
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import privileged_worker_session
from xing.models.content import Content, ContentVersion
from xing.services.voice_samples import sample_origin
from xing.worker import runner

API = "/api/v1"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"voice-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


def _article(index: int) -> str:
    """三段的存量文章。段落长度落在范文区间（60~320 字）内。"""
    one = (
        f"我第 {index} 次删掉了写好的稿子。不是没东西写，是写了也没人想看。"
        "读者不缺信息，缺的是判断。判断这件事，模型替不了你，只有真的做过的人"
        "才说得出那句「我试过，不行」。"
    )
    two = (
        "所以我现在只问一个问题：这句话，只有我能说吗？如果换个人也能说，"
        "那它就不值得占一篇文章的位置。内容不是把资料排整齐，是把你交出去。"
        "怕被看见的人，写不出有判断的字。"
    )
    three = (
        "写到最后，留下来的不是技巧，是取舍。你放弃了多少正确的废话，"
        "才换来一句自己的话。这个账，读者算得比你清楚。"
    )
    return f"{one}\n\n{two}\n\n{three}"


async def _drain(workspace_id: str) -> list[str]:
    statuses: list[str] = []
    for _ in range(12):
        outcome = await runner.claim_and_run(
            worker_id="voice-test", workspace_id=UUID(workspace_id)
        )
        if outcome is None:
            break
        statuses.append(outcome.status)
    return statuses


async def test_voice_learning_loop(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    bodies: list[str] = []
    for index in range(5):
        body = _article(index)
        bodies.append(body)
        imported = await client.post(
            f"{API}/workspaces/{workspace_id}/assets/import",
            json={
                "title": f"存量文章 {index}",
                "text": body,
                "asset_type": "ARTICLE",
                "asset_kind": "SOURCE",
                "source_type": "PASTE",
            },
        )
        assert imported.status_code == 201, imported.text

    # 5 篇导入共享一个自动重算窗口，只应产生一个任务。
    statuses = await _drain(workspace_id)
    assert statuses, "导入后应当有 derive_voice 任务"
    assert all(status == "SUCCEEDED" for status in statuses), statuses

    voice = await client.get(f"{API}/workspaces/{workspace_id}/voice")
    assert voice.status_code == 200, voice.text
    detail = voice.json()
    assert detail["exists"] is True
    assert detail["version_number"] == 1, "第一次重算必须从 v1 开始"
    assert detail["sample_count"] == 5
    assert detail["confidence"] == 1.0
    assert detail["fingerprint"]["sentence"]["mean"] > 0

    preview = await client.get(f"{API}/workspaces/{workspace_id}/voice/preview")
    assert preview.status_code == 200, preview.text
    text_block = preview.json()["text"] or ""
    # 预览展示真正会进写作 prompt 的风格包：整篇原文范文（不是统计+切片）。
    assert "【作者原文范文（学写法，不抄内容）】" in text_block
    # 整篇入选，不截断：开头与收尾都在（最多 3 篇，任一索引都可）。
    assert any(f"我第 {index} 次删掉了写好的稿子。" in text_block for index in range(5))
    assert "这个账，读者算得比你清楚。" in text_block

    # 同一轮重算顺带产出标题档案：5 个历史标题足够。
    title_detail = await client.get(
        f"{API}/workspaces/{workspace_id}/voice", params={"kind": "TITLE"}
    )
    assert title_detail.status_code == 200, title_detail.text
    assert title_detail.json()["exists"] is True
    assert title_detail.json()["version_number"] == 1
    title_preview = await client.get(
        f"{API}/workspaces/{workspace_id}/voice/preview", params={"kind": "TITLE"}
    )
    assert title_preview.status_code == 200, title_preview.text
    assert "【标题偏好】" in (title_preview.json()["text"] or "")

    # 范文向量是重算之后的附加步骤；stub 嵌入也应写进去。
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        embedded = (
            await conn.execute(
                text(
                    "select count(*) from style_exemplars "
                    "where workspace_id = :ws and embedding is not null"
                ),
                {"ws": workspace_id},
            )
        ).scalar_one()
    await admin.dispose()
    assert embedded >= 1

    # 手动重算：同一版本连点去重；跑完之后版本推进到 v2。
    first = await client.post(f"{API}/workspaces/{workspace_id}/voice/rebuild", json={})
    second = await client.post(f"{API}/workspaces/{workspace_id}/voice/rebuild", json={})
    assert first.status_code == 202, first.text
    assert second.status_code == 202, second.text
    assert first.json()["task_id"] == second.json()["task_id"]
    await _drain(workspace_id)

    detail = (await client.get(f"{API}/workspaces/{workspace_id}/voice")).json()
    assert detail["version_number"] == 2


async def test_rebuild_without_samples_returns_422(client: AsyncClient, workspace: dict) -> None:
    response = await client.post(
        f"{API}/workspaces/{workspace['id']}/voice/rebuild", json={}
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "VOICE_NO_SAMPLES"


async def test_title_rebuild_requires_title_samples(client: AsyncClient, workspace: dict) -> None:
    response = await client.post(
        f"{API}/workspaces/{workspace['id']}/voice/rebuild",
        json={"kind": "TITLE"},
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "VOICE_NO_TITLE_SAMPLES"


async def test_confirming_selection_upgrades_it_to_human_signal(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    response = await client.post(
        f"{API}/workspaces/{workspace_id}/voice/feedback",
        json={
            "before": "这件事很重要。",
            "after": "这件事我试过，真的重要。",
            "origin": "SELECTION",
        },
    )
    assert response.status_code == 200, response.text
    event_id = (
        await client.get(f"{API}/workspaces/{workspace_id}/voice/feedback")
    ).json()[0]["id"]

    resolved = await client.post(
        f"{API}/workspaces/{workspace_id}/voice/feedback/{event_id}/resolve",
        json={"action": "CONSUME"},
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "CONSUMED"
    assert resolved.json()["origin"] == "USER_REVISION"


async def test_human_edit_creates_feedback_event(client: AsyncClient, workspace: dict) -> None:
    """导入稿被本人改一版，必须产生一条可学习的反馈事件。

    这条路径走的是 ``/assets/{id}/versions``，不是内容台的版本接口；两条
    保存路径都有采集，才算「改写 diff 采集」真正落地。
    """
    workspace_id = workspace["id"]
    body = _article(0)
    imported = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/import",
        json={
            "title": "存量文章",
            "text": body,
            "asset_type": "ARTICLE",
            "asset_kind": "SOURCE",
            "source_type": "PASTE",
        },
    )
    assert imported.status_code == 201, imported.text
    asset_id = imported.json()["asset"]["id"]
    await _drain(workspace_id)

    edited = body.replace("判断这件事，模型替不了你", "判断这件事，模型真的替不了你")
    versioned = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/{asset_id}/versions",
        json={"body": edited, "change_summary": "改一句语气"},
    )
    assert versioned.status_code == 201, versioned.text
    await _drain(workspace_id)

    detail = (await client.get(f"{API}/workspaces/{workspace_id}/voice")).json()
    assert detail["pending_feedback"] >= 1

    rebuilt = await client.post(f"{API}/workspaces/{workspace_id}/voice/rebuild", json={})
    assert rebuilt.status_code == 202, rebuilt.text
    await _drain(workspace_id)

    detail = (await client.get(f"{API}/workspaces/{workspace_id}/voice")).json()
    assert detail["version_number"] == 2
    assert detail["pending_feedback"] == 0


async def test_voice_feedback_and_evaluate(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    body = _article(0)
    imported = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/import",
        json={
            "title": "存量文章",
            "text": body,
            "asset_type": "ARTICLE",
            "asset_kind": "SOURCE",
            "source_type": "PASTE",
        },
    )
    assert imported.status_code == 201, imported.text
    await _drain(workspace_id)

    feedback = await client.post(
        f"{API}/workspaces/{workspace_id}/voice/feedback",
        json={
            "before": "AI 正在深刻改变内容行业。",
            "after": "AI 已经开始改变我们生产内容的方式，而且比很多人想得更快。",
            "origin": "EXPLICIT",
        },
    )
    assert feedback.status_code == 200, feedback.text
    payload = feedback.json()
    assert payload["recorded"] is True
    assert payload["edit_type"] in {"VOICE", "TONE"}

    pending = await client.get(
        f"{API}/workspaces/{workspace_id}/voice/feedback",
        params={"status": "PENDING"},
    )
    assert pending.status_code == 200, pending.text
    events = pending.json()
    assert events and events[0]["before_text"]

    resolved = await client.post(
        f"{API}/workspaces/{workspace_id}/voice/feedback/{events[0]['id']}/resolve",
        json={"action": "REJECT"},
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "REJECTED"

    again = await client.post(
        f"{API}/workspaces/{workspace_id}/voice/feedback/{events[0]['id']}/resolve",
        json={"action": "CONSUME"},
    )
    assert again.status_code == 409, again.text
    assert again.json()["code"] == "VOICE_FEEDBACK_NOT_PENDING"

    detail = (await client.get(f"{API}/workspaces/{workspace_id}/voice")).json()
    assert detail["pending_feedback"] == 0

    evaluated = await client.post(
        f"{API}/workspaces/{workspace_id}/voice/evaluate",
        json={"text": body, "content_type": "GENERAL"},
    )
    assert evaluated.status_code == 200, evaluated.text
    result = evaluated.json()
    assert result["verdict"] in {"IN_ENVELOPE", "DRIFTED", "UNKNOWN"}
    assert result["version_number"] >= 1
    assert isinstance(result["issues"], list)

    # 没有 VIDEO_SCRIPT 专属样本时，评测与写作一样回退 GENERAL，不能把空集合当结论。
    fallback = await client.post(
        f"{API}/workspaces/{workspace_id}/voice/evaluate",
        json={"text": body, "content_type": "VIDEO_SCRIPT"},
    )
    assert fallback.status_code == 200, fallback.text
    fallback_body = fallback.json()
    assert fallback_body["version_number"] >= 1
    assert fallback_body["reference_docs"] >= 1

    empty = await client.post(
        f"{API}/workspaces/{workspace_id}/voice/evaluate", json={}
    )
    assert empty.status_code == 422

def test_sample_origin_buckets() -> None:
    """四档来源标签：只有人写的那两档能进声音档案。"""
    assert sample_origin("PASTE", machine_authored=False, status="READY") == "HUMAN_IMPORTED"
    assert (
        sample_origin("GENERATED", machine_authored=False, status="READY") == "HUMAN_REWRITTEN"
    )
    assert (
        sample_origin("GENERATED", machine_authored=True, status="READY")
        == "MACHINE_APPROVED_UNCHANGED"
    )
    assert sample_origin("GENERATED", machine_authored=True, status="DRAFT") == "MACHINE_DRAFT"


async def test_machine_written_ready_draft_never_becomes_a_voice_sample(
    client: AsyncClient, workspace: dict
) -> None:
    """AI 稿被署名 READY，不会回流成作者样本；人重写过的版本才会。

    这正是「越用越像 AI」的回灌入口：writer / rewriter 的当前版本带着
    ``metadata.agent``，以前只看 ``status == READY`` 就把它当成了作者手笔。
    """
    workspace_id = workspace["id"]
    for index in range(2):
        imported = await client.post(
            f"{API}/workspaces/{workspace_id}/assets/import",
            json={
                "title": f"存量文章 {index}",
                "text": _article(index),
                "asset_type": "ARTICLE",
                "asset_kind": "SOURCE",
                "source_type": "PASTE",
            },
        )
        assert imported.status_code == 201, imported.text

    # 机器写、人只点了 READY 的稿子：当前版本带着 agent=writer。
    machine = await client.post(
        f"{API}/workspaces/{workspace_id}/contents",
        json={"title": "AI 稿", "content_type": "ARTICLE", "body": _article(7)},
    )
    assert machine.status_code == 201, machine.text
    machine_id = machine.json()["id"]
    async with privileged_worker_session() as session:
        content = await session.get(Content, UUID(machine_id))
        assert content is not None
        session.add(
            ContentVersion(
                workspace_id=content.workspace_id,
                content_id=content.id,
                version_number=2,
                title=content.title,
                body=_article(7) + "模型补上的结尾。",
                extra_metadata={"agent": "writer"},
                change_summary="writer 生成",
            )
        )
        content.current_version_number = 2
        await session.commit()
    ready = await client.post(f"{API}/workspaces/{workspace_id}/assets/{machine_id}/ready", json={})
    assert ready.status_code == 200, ready.text

    # 机器起草、人重写一版后才定稿的稿子：该被学。
    rewritten = await client.post(
        f"{API}/workspaces/{workspace_id}/contents",
        json={"title": "人改过的稿", "content_type": "ARTICLE", "body": _article(8)},
    )
    assert rewritten.status_code == 201, rewritten.text
    rewritten_id = rewritten.json()["id"]
    edited = await client.post(
        f"{API}/workspaces/{workspace_id}/contents/{rewritten_id}/versions",
        json={"body": _article(9), "change_summary": "自己重写"},
    )
    assert edited.status_code == 201, edited.text
    ready2 = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/{rewritten_id}/ready", json={}
    )
    assert ready2.status_code == 200, ready2.text

    rebuilt = await client.post(f"{API}/workspaces/{workspace_id}/voice/rebuild", json={})
    assert rebuilt.status_code == 202, rebuilt.text
    statuses = await _drain(workspace_id)
    assert all(status == "SUCCEEDED" for status in statuses), statuses

    detail = (await client.get(f"{API}/workspaces/{workspace_id}/voice")).json()
    assert detail["exists"] is True
    # 2 篇导入 + 1 篇人重写；机器署名的那篇不算。
    assert detail["sample_count"] == 3
    preview = await client.get(f"{API}/workspaces/{workspace_id}/voice/preview")
    assert "模型补上的结尾" not in (preview.json()["text"] or "")

async def test_manual_voice_rules_are_versioned_and_locked(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    for index in range(5):
        imported = await client.post(
            f"{API}/workspaces/{workspace_id}/assets/import",
            json={
                "title": f"规则来源 {index}",
                "text": _article(index),
                "asset_type": "ARTICLE",
                "asset_kind": "SOURCE",
                "source_type": "PASTE",
            },
        )
        assert imported.status_code == 201, imported.text
    await _drain(workspace_id)

    before = (await client.get(f"{API}/workspaces/{workspace_id}/voice")).json()
    assert before["exists"] is True
    assert before["version_number"] == 1

    patched = await client.patch(
        f"{API}/workspaces/{workspace_id}/voice",
        json={
            "tone": "克制、短句、只写亲身经历",
            "habits": ["一段只讲一件事"],
            "banned": ["赋能", "闭环"],
            "avoid_patterns": ["不是 A 而是 B"],
            "locked_fields": ["tone", "habits", "banned", "avoid_patterns"],
        },
    )
    assert patched.status_code == 200, patched.text
    detail = patched.json()
    assert detail["version_number"] == 2
    assert detail["rules"]["tone"] == "克制、短句、只写亲身经历"
    assert detail["rules"]["habits"] == ["一段只讲一件事"]
    assert detail["locked_fields"] == ["tone", "habits", "banned", "avoid_patterns"]

    preview = (await client.get(f"{API}/workspaces/{workspace_id}/voice/preview")).json()
    text_block = preview["text"] or ""
    assert "语气：克制、短句、只写亲身经历" in text_block
    assert "禁用词：赋能、闭环" in text_block
    assert "少用这些句式：不是 A 而是 B" in text_block
    assert "一段只讲一件事" in text_block

    rebuilt = await client.post(f"{API}/workspaces/{workspace_id}/voice/rebuild", json={})
    assert rebuilt.status_code == 202, rebuilt.text
    await _drain(workspace_id)
    after = (await client.get(f"{API}/workspaces/{workspace_id}/voice")).json()
    assert after["version_number"] == 3
    assert after["rules"]["tone"] == "克制、短句、只写亲身经历"
    assert after["rules"]["banned"] == ["赋能", "闭环"]
    assert after["locked_fields"] == ["tone", "habits", "banned", "avoid_patterns"]

    empty = await client.patch(f"{API}/workspaces/{workspace_id}/voice", json={})
    assert empty.status_code == 422
    assert empty.json()["code"] == "VOICE_PATCH_EMPTY"

