"""Article brief -> draft integration contracts."""

from __future__ import annotations

import json

from tests._chat_stub import patch_legacy_recipe_model
from xing.core.dev_identity import ensure_dev_identity
from xing.db.worker import privileged_worker_session
from xing.llm.direct import TaskResponse as LlmResponse
from xing.models.task import Task
from xing.worker.context import TaskContext
from xing.worker.handlers import get_handler


def _brief_payload(source_quote: str) -> dict:
    return {
        "working_title": "签字权的真空",
        "goal": "解释签字为什么变成责任转嫁",
        "audience": "带团队的技术负责人",
        "audience_state": "他们见过签字，但没把签字当成责任设计问题。",
        "angle": "把签字从流程动作重新定义为责任分配。",
        "thesis": "签字不是技术判断，而是责任转嫁机制。",
        "keywords": ["签字", "责任"],
        "title_options": [f"标题 {index}" for index in range(1, 9)],
        "hook": "为什么每个团队都在签字，却没人真正负责？",
        "outline": [
            {
                "heading": "签字到底在确认什么",
                "purpose": "让读者看到签字不是技术动作。",
                "key_points": [source_quote],
                "evidence_refs": [0],
                "est_chars": 500,
            },
            {
                "heading": "责任如何被流程稀释",
                "purpose": "解释流程为什么让责任消失。",
                "key_points": ["集体决策会扩散责任"],
                "evidence_refs": [0],
                "est_chars": 500,
            },
            {
                "heading": "怎么改",
                "purpose": "给读者一个可执行方向。",
                "key_points": ["明确责任人"],
                "evidence_refs": [0],
                "est_chars": 500,
            },
        ],
        "story_beats": ["场景", "冲突", "判断"],
        "style": "冷静、具体、以判断为主",
        "cta": "检查你们团队的签字流程。",
        "risks": ["不要把责任转嫁说成个人道德问题"],
        "evidence_gaps": ["缺少真实团队案例"],
    }


async def test_article_draft_creates_article_from_brief(client, monkeypatch):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"
    source_quote = "签字不是技术判断，是责任转嫁。"
    created = await client.post(
        f"{base}/contents", json={"title": "来源", "body": source_quote}
    )
    assert created.status_code == 201, created.text
    source_id = created.json()["id"]

    brief_payload = _brief_payload(source_quote)
    draft_payload = {
        "title": "签字权的真空：责任如何被流程稀释",
        "body": "签字不是技术判断，是责任转嫁。团队需要把责任重新写回流程。",
        "facts_used": [{"claim": "签字是责任转嫁", "quote": source_quote}],
        "self_check": {"within_length": True, "no_new_facts": True},
    }

    async def fake_call_model(*args, **kwargs):
        prompt = kwargs.get("prompt", "")
        payload = brief_payload if "RECIPE: article.brief" in prompt else draft_payload
        return LlmResponse(
            text=json.dumps(payload, ensure_ascii=False),
            input_tokens=10,
            output_tokens=20,
            model="stub-1",
            request={},
            response={},
        )

    patch_legacy_recipe_model(monkeypatch, fake_call_model)

    queued_brief = await client.post(
        f"{base}/article-briefs",
        json={
            "topic": "签字权的真空",
            "objective": "解释责任转嫁",
            "audience": "技术负责人",
            "source_asset_ids": [source_id],
        },
    )
    assert queued_brief.status_code == 202, queued_brief.text
    brief_task_id = queued_brief.json()["task_id"]
    async with privileged_worker_session() as session:
        brief_task = await session.get(Task, brief_task_id)
    brief_handler = get_handler("write_article_brief")
    assert brief_handler is not None
    brief_result = await brief_handler(TaskContext.from_task(brief_task))
    await client.post(
        f"{base}/tasks/{brief_task_id}/cancel", params={"reason": "test cleanup"}
    )

    queued_draft = await client.post(
        f"{base}/article-drafts",
        json={"brief_asset_id": brief_result["content_id"], "target_chars": 1200},
    )
    assert queued_draft.status_code == 202, queued_draft.text
    draft_task_id = queued_draft.json()["task_id"]
    async with privileged_worker_session() as session:
        draft_task = await session.get(Task, draft_task_id)
    draft_handler = get_handler("write_article_draft")
    assert draft_handler is not None
    draft_result = await draft_handler(TaskContext.from_task(draft_task))
    await client.post(
        f"{base}/tasks/{draft_task_id}/cancel", params={"reason": "test cleanup"}
    )

    asset = await client.get(f"{base}/assets/{draft_result['content_id']}")
    assert asset.status_code == 200, asset.text
    body = asset.json()
    assert body["asset_type"] == "ARTICLE"
    assert body["parent_asset_id"] == brief_result["content_id"]
    assert body["current_version"]["metadata"]["brief_asset_id"] == brief_result["content_id"]
    assert body["current_version"]["metadata"]["facts_used"][0]["quote"] == source_quote
