"""一键追爆款（chase_viral）端到端契约：创建 → analyze_viral → generate_viral_draft。"""

from __future__ import annotations

import json
from uuid import UUID, uuid4

from tests._chat_stub import patch_legacy_recipe_model
from xing.core.dev_identity import ensure_dev_identity
from xing.db.worker import privileged_worker_session
from xing.llm.direct import TaskResponse as LlmResponse
from xing.models.task import Task
from xing.worker.context import TaskContext
from xing.worker.handlers import get_handler

GENE_CARD = {
    "thesis": "爆款不是因为信息多，而是把一句人人有共鸣的判断说透了",
    "hook": {
        "type": "反常识",
        "pattern": "先否定常识，再给出一个具体场景",
        "why_it_works": "让人想确认自己是不是被说中了",
    },
    "structure": [
        {"part": "钩子", "role": "制造认知冲突", "summary": "先抛反常识结论"},
        {"part": "论据", "role": "用场景证明", "summary": "列出三个熟悉的生活场景"},
        {"part": "收尾", "role": "给出行动", "summary": "让读者做一个具体改变"},
    ],
    "emotion_triggers": ["被理解", "焦虑"],
    "stance": "把注意力从工具转回判断本身",
    "audience_tension": "知道很多方法却做不出结果",
    "evidence_types": ["个人经历", "清单"],
    "transferable_patterns": ["反常识开头 + 三个场景", "短句节奏", "结尾给具体动作"],
    "non_replicable_factors": ["作者本身的身份背书"],
    "risks": ["避免把个案说成普遍规律"],
}

ANGLES = [
    {
        "id": "a1",
        "title": "别再收藏方法了",
        "angle": "从执行阻力切入，解释收藏为什么变成逃避",
        "hook": "你收藏了几百个方法，为什么一个都没用上？",
        "why_it_fits": "受众正在被信息过载困住",
        "differentiation": "把矛头从方法质量转向执行成本",
        "evidence_needed": ["三组用户访谈"],
        "risk_level": "LOW",
        "similarity_risk": "LOW",
        "score": 88,
        "recommended": True,
    },
    {
        "id": "a2",
        "title": "真正的门槛是决策",
        "angle": "从决策疲劳切入",
        "hook": "你不是缺方法，你是缺一个不用再选的机会。",
        "why_it_fits": "和原文立场相反，能形成讨论",
        "differentiation": "提出反方视角",
        "evidence_needed": ["决策疲劳研究"],
        "risk_level": "MEDIUM",
        "similarity_risk": "LOW",
        "score": 76,
        "recommended": False,
    },
    {
        "id": "a3",
        "title": "给刚入行的人一份减法清单",
        "angle": "换人群：只讲新手最该砍掉的三件事",
        "hook": "刚入行的人最该做的不是学更多，而是先删掉三件事。",
        "why_it_fits": "人群更具体、更容易转发",
        "differentiation": "换人群 + 可执行清单",
        "evidence_needed": ["新手常见误区样本"],
        "risk_level": "LOW",
        "similarity_risk": "MEDIUM",
        "score": 70,
        "recommended": False,
    },
]

DRAFT = {
    "title": "收藏夹不是能力",
    "hook": "你收藏了几百个方法，为什么一个都没用上？",
    "body": (
        "## 收藏为什么像学习\n\n因为点收藏那一下，大脑先替你爽完了。\n\n"
        "## 真正卡住你的是什么\n\n不是方法不够，是每次都要重新做判断。"
    ),
    "structure": ["钩子", "拆收藏心理", "给出减法"],
    "originality_check": {
        "rewritten_not_copied": True,
        "new_angle_added": True,
        "no_fabricated_facts": True,
    },
}

PAYLOAD = {
    "platform": "xiaohongshu",
    "source_url": "https://example.com/viral-post/1",
    "title": "为什么你收藏了几百个方法，却一个都没用上？",
    "body": (
        "你收藏了几百个方法，却一个都没用上。不是因为方法不好，"
        "而是因为收藏本身让你误以为自己在进步。"
    ),
    "author": "某位创作者",
    "metrics": {
        "likes": 12000,
        "comments": 800,
        "shares": 300,
        "saves": 2000,
        "age_hours": 12,
        "followers": 50000,
    },
}


def _fake_model():
    async def fake_call_model(*args, **kwargs):
        prompt = kwargs.get("prompt", "")
        if "RECIPE: viral.deconstruct" in prompt:
            payload = GENE_CARD
        elif "RECIPE: viral.angle" in prompt:
            payload = {"angles": ANGLES, "recommended_angle_id": "a1"}
        elif "RECIPE: viral.draft" in prompt:
            payload = DRAFT
        else:
            raise AssertionError(f"unexpected recipe prompt: {prompt[:200]}")
        return LlmResponse(
            text=json.dumps(payload, ensure_ascii=False),
            input_tokens=10,
            output_tokens=20,
            model="stub-1",
            request={},
            response={},
        )

    return fake_call_model


async def _load_task(task_id: str) -> Task:
    async with privileged_worker_session() as session:
        task = await session.get(Task, UUID(task_id))
    assert task is not None
    return task


async def _cancel(client, base: str, *task_ids: str) -> None:
    for task_id in task_ids:
        await client.post(f"{base}/tasks/{task_id}/cancel", params={"reason": "test cleanup"})


async def test_chase_viral_full_chain_with_fake_model(client, monkeypatch):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"
    patch_legacy_recipe_model(monkeypatch, _fake_model())

    created = await client.post(f"{base}/viral-reports", json=PAYLOAD)
    assert created.status_code == 201, created.text
    report = created.json()
    assert report["status"] == "QUEUED"
    assert report["analyze_task_id"]
    assert report["viral_score"] is None
    assert report["tier"] is None

    analyze_task = await _load_task(report["analyze_task_id"])
    assert analyze_task.task_type == "analyze_viral"
    analyze = get_handler("analyze_viral")
    assert analyze is not None
    analyzed = await analyze(TaskContext.from_task(analyze_task))
    assert analyzed["viral_score"] > 0
    assert analyzed["tier"] in {"S", "A", "B", "C"}
    assert analyzed["angles_task_id"]

    after_analyze = await client.get(f"{base}/viral-reports/{report['id']}")
    assert after_analyze.status_code == 200, after_analyze.text
    midway = after_analyze.json()
    assert midway["status"] == "ANALYZING"
    assert midway["viral_score"] == analyzed["viral_score"]
    assert midway["score_breakdown"]["tier"] == analyzed["tier"]
    assert midway["gene_card"]["hook"]["type"] == "反常识"
    assert midway["angles"] == []
    assert midway["angles_task_id"] == analyzed["angles_task_id"]
    assert midway["signals"]["title_chars"] == len(PAYLOAD["title"])

    angles_task = await _load_task(analyzed["angles_task_id"])
    assert angles_task.task_type == "viral_angles"
    assert list(angles_task.depends_on) == [analyze_task.id]
    make_angles = get_handler("viral_angles")
    assert make_angles is not None
    angled = await make_angles(TaskContext.from_task(angles_task))
    assert angled["recommended_angle_id"] == "a1"
    assert angled["angle_count"] == 3
    assert angled["draft_task_id"]

    detail = await client.get(f"{base}/viral-reports/{report['id']}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["status"] == "ANGLES_READY"
    assert [angle["id"] for angle in body["angles"]] == ["a1", "a2", "a3"]
    assert [angle["recommended"] for angle in body["angles"]] == [True, False, False]
    assert body["selected_angle_id"] == "a1"
    assert body["draft_task_id"] == angled["draft_task_id"]

    draft_task = await _load_task(angled["draft_task_id"])
    assert draft_task.task_type == "generate_viral_draft"
    assert list(draft_task.depends_on) == [angles_task.id]
    generate = get_handler("generate_viral_draft")
    assert generate is not None
    drafted = await generate(TaskContext.from_task(draft_task))
    assert drafted["angle_id"] == "a1"

    final = (await client.get(f"{base}/viral-reports/{report['id']}")).json()
    assert final["status"] == "DRAFT_READY"
    assert final["content_id"] == drafted["content_id"]

    asset = await client.get(f"{base}/assets/{drafted['content_id']}")
    assert asset.status_code == 200, asset.text
    asset_body = asset.json()
    assert asset_body["asset_type"] == "ARTICLE"
    assert asset_body["asset_kind"] == "COMPOSED"
    assert asset_body["source_type"] == "GENERATED"
    assert asset_body["title"] == DRAFT["title"]
    assert asset_body["current_version"]["body"] == DRAFT["body"]
    metadata = asset_body["current_version"]["metadata"]
    assert metadata["viral_report_id"] == report["id"]
    assert metadata["angle_id"] == "a1"
    assert metadata["platform"] == "xiaohongshu"
    assert metadata["gene_card"]["hook"]["type"] == "反常识"

    # 第二个角度：换角度重出 + 同角度幂等
    second = await client.post(
        f"{base}/viral-reports/{report['id']}/generate", json={"angle_id": "a2"}
    )
    assert second.status_code == 202, second.text
    second_body = second.json()
    assert second_body["selected_angle_id"] == "a2"
    assert second_body["draft_task_id"] != angled["draft_task_id"]
    repeat = await client.post(
        f"{base}/viral-reports/{report['id']}/generate", json={"angle_id": "a2"}
    )
    assert repeat.json()["draft_task_id"] == second_body["draft_task_id"]

    second_task = await _load_task(second_body["draft_task_id"])
    redrafted = await generate(TaskContext.from_task(second_task))
    assert redrafted["angle_id"] == "a2"
    assert redrafted["content_id"] != drafted["content_id"]
    after_second = (await client.get(f"{base}/viral-reports/{report['id']}")).json()
    assert after_second["status"] == "DRAFT_READY"
    assert after_second["content_id"] == redrafted["content_id"]

    bad = await client.post(
        f"{base}/viral-reports/{report['id']}/generate", json={"angle_id": "missing"}
    )
    assert bad.status_code == 400
    assert bad.json()["code"] == "VIRAL_ANGLE_NOT_FOUND"

    await _cancel(
        client,
        base,
        second_body["draft_task_id"],
        angled["draft_task_id"],
        analyzed["angles_task_id"],
        report["analyze_task_id"],
    )


async def test_chase_viral_runs_with_stub_provider(client):
    """不 mock 模型：stub 按 output_schema 合成合法响应并通过校验。"""
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"

    payload = {k: v for k, v in PAYLOAD.items() if k != "metrics"}
    created = await client.post(f"{base}/viral-reports", json=payload)
    assert created.status_code == 201, created.text
    report = created.json()

    analyze_task = await _load_task(report["analyze_task_id"])
    analyze = get_handler("analyze_viral")
    assert analyze is not None
    analyzed = await analyze(TaskContext.from_task(analyze_task))
    assert analyzed["tier"] == "UNSCORED"
    assert analyzed["viral_score"] == 0.0
    assert analyzed["angles_task_id"]

    angles_task = await _load_task(analyzed["angles_task_id"])
    make_angles = get_handler("viral_angles")
    assert make_angles is not None
    angled = await make_angles(TaskContext.from_task(angles_task))
    assert angled["draft_task_id"]

    detail = (await client.get(f"{base}/viral-reports/{report['id']}")).json()
    assert detail["status"] == "ANGLES_READY"
    assert len(detail["angles"]) == 3
    assert len({angle["id"] for angle in detail["angles"]}) == 3
    assert detail["recommended_angle_id"] == detail["angles"][0]["id"]
    assert sum(1 for angle in detail["angles"] if angle["recommended"]) == 1

    draft_task = await _load_task(angled["draft_task_id"])
    generate = get_handler("generate_viral_draft")
    assert generate is not None
    drafted = await generate(TaskContext.from_task(draft_task))
    final = (await client.get(f"{base}/viral-reports/{report['id']}")).json()
    assert final["status"] == "DRAFT_READY"
    assert final["content_id"] == drafted["content_id"]

    await _cancel(
        client,
        base,
        angled["draft_task_id"],
        analyzed["angles_task_id"],
        report["analyze_task_id"],
    )


async def test_chase_viral_validation_and_early_generate(client):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"

    blank = await client.post(
        f"{base}/viral-reports", json={"platform": "x", "title": "   ", "body": "正文"}
    )
    assert blank.status_code == 422

    created = await client.post(
        f"{base}/viral-reports", json={"title": "普通爆款标题", "body": "正文内容"}
    )
    assert created.status_code == 201, created.text
    report = created.json()
    assert report["platform"] == "generic"

    early = await client.post(f"{base}/viral-reports/{report['id']}/generate", json={})
    assert early.status_code == 409
    assert early.json()["code"] == "VIRAL_NOT_READY"

    missing = await client.get(f"{base}/viral-reports/{uuid4()}")
    assert missing.status_code == 404
    assert missing.json()["code"] == "VIRAL_REPORT_NOT_FOUND"

    listed = await client.get(f"{base}/viral-reports")
    assert listed.status_code == 200, listed.text
    ids = [item["id"] for item in listed.json()]
    assert report["id"] in ids
    summary = next(item for item in listed.json() if item["id"] == report["id"])
    assert summary["status"] == "QUEUED"
    assert summary["angles_count"] == 0

    await _cancel(client, base, report["analyze_task_id"])


def _xhs_state_html() -> str:
    from datetime import UTC, datetime, timedelta

    now = datetime.now(UTC)
    state = {
        "note": {
            "noteDetailMap": {
                "65f0": {
                    "note": {
                        "title": "为什么你收藏了几百个方法，却一个都没用上？",
                        "desc": (
                            "你收藏了几百个方法，却一个都没用上。不是因为方法不好，"
                            "而是因为收藏本身让你误以为自己在进步。这背后的执行阻力值得写清楚。"
                        ),
                        "user": {"nickname": "林深"},
                        "interactInfo": {
                            "likedCount": "1.2万",
                            "collectedCount": "3500",
                            "commentCount": "86",
                            "shareCount": "420",
                        },
                        "time": int((now - timedelta(hours=12)).timestamp() * 1000),
                    }
                }
            }
        }
    }
    return (
        "<html><body><script>window.__INITIAL_STATE__="
        + json.dumps(state, ensure_ascii=False)
        + "</script></body></html>"
    )


XHS_URL = "https://www.xiaohongshu.com/explore/65f0"


async def test_fetch_link_preview_and_url_only_create(client, monkeypatch):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"

    async def fake_fetch(url: str, *, timeout: float = 12.0):
        assert url == XHS_URL
        return _xhs_state_html(), XHS_URL

    monkeypatch.setattr("xing.viral.fetcher.fetch_viral_html", fake_fetch)

    preview = await client.post(f"{base}/viral-reports/fetch-link", json={"url": XHS_URL})
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert data["platform"] == "xiaohongshu"
    assert data["adapter"] == "xiaohongshu"
    assert data["title"] == "为什么你收藏了几百个方法，却一个都没用上？"
    assert data["author"] == "林深"
    assert data["metrics"]["likes"] == 12000
    assert data["metrics"]["saves"] == 3500
    assert data["confidence"] == "HIGH"
    assert data["warnings"] == []

    created = await client.post(f"{base}/viral-reports", json={"source_url": XHS_URL})
    assert created.status_code == 201, created.text
    report = created.json()
    assert report["platform"] == "xiaohongshu"
    assert report["title"] == data["title"]
    assert report["body"].startswith("你收藏了几百个方法")
    assert report["author"] == "林深"
    assert report["metrics"]["likes"] == 12000
    assert 11 <= report["metrics"]["age_hours"] <= 13
    assert report["status"] == "QUEUED"
    assert report["analyze_task_id"]

    await _cancel(client, base, report["analyze_task_id"])


async def test_fetch_link_preview_reports_actionable_errors(client, monkeypatch):
    from xing.viral.fetcher import ViralLinkError

    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"

    async def blocked(_url: str, *, timeout: float = 12.0):
        raise ViralLinkError(
            "没有提取到正文（可能需要登录或由脚本渲染），请手动粘贴正文",
            code="VIRAL_FETCH_EMPTY",
        )

    monkeypatch.setattr("xing.viral.fetcher.fetch_viral_html", blocked)

    preview = await client.post(f"{base}/viral-reports/fetch-link", json={"url": XHS_URL})
    assert preview.status_code == 422
    assert preview.json()["code"] == "VIRAL_FETCH_EMPTY"

    created = await client.post(f"{base}/viral-reports", json={"source_url": XHS_URL})
    assert created.status_code == 422
    assert created.json()["code"] == "VIRAL_FETCH_EMPTY"

    # 标题正文已提供时，链接补指标失败不阻塞创建
    fallback = await client.post(
        f"{base}/viral-reports",
        json={
            "source_url": XHS_URL,
            "title": "手动粘贴的标题",
            "body": "手动粘贴的正文内容，足够撑起一次拆解。",
        },
    )
    assert fallback.status_code == 201, fallback.text
    assert fallback.json()["title"] == "手动粘贴的标题"
    await _cancel(client, base, fallback.json()["analyze_task_id"])

    # 既没有正文也没有链接 → 422
    empty = await client.post(f"{base}/viral-reports", json={"platform": "xiaohongshu"})
    assert empty.status_code == 422
