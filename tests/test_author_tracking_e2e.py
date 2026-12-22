"""T1.9 端到端：添加作者 → 同步 → 作品 → 追爆款 → 字幕 → 结构 → 分析 → 角度 → 成稿。"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from tests._chat_stub import patch_legacy_recipe_model
from tests.test_viral_video import ANGLES, DRAFT, GENE_CARD, VIDEO_STRUCTURE, _fake_model
from xing.core.config import settings
from xing.db.session import SessionLocal, bind_browser_agent_rls
from xing.db.worker import privileged_worker_session
from xing.models.task import Task
from xing.schemas.browser_author_sync import AuthorSyncCompleteIn, AuthorWorkItem
from xing.services import author_service
from xing.services.browser_device_service import BrowserDeviceContext
from xing.viral.transcribe import TranscriptResult, TranscriptSegment
from xing.worker.context import TaskContext
from xing.worker.handlers import get_handler

API = "/api/v1"
AUTHOR_ID = "MS4wLjABAAAA_e2e_test"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"pytest-e2e-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


async def _pair(client: AsyncClient, workspace_id: str) -> tuple[str, str]:
    code = await client.post(
        f"{API}/workspaces/{workspace_id}/browser-devices/pairing-codes",
        json={"device_name_hint": "e2e-test"},
    )
    assert code.status_code == 201, code.text
    paired = await client.post(
        f"{API}/browser-agent/pair",
        json={
            "code": code.json()["code"],
            "device_name": "e2e-test",
            "agent_version": "t1.9-test",
            "os": "win32",
            "capabilities": {"author_sync": ["douyin"]},
        },
    )
    assert paired.status_code == 200, paired.text
    body = paired.json()
    return body["device_id"], body["token"]


async def _account(client: AsyncClient, workspace_id: str, device_id: str) -> str:
    response = await client.post(
        f"{API}/workspaces/{workspace_id}/platform-accounts",
        json={
            "device_id": device_id,
            "platform": "DOUYIN",
            "profile_key": "douyin-main",
            "display_name": "抖音主号",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _complete_sync(workspace_id: str, device_id: str) -> None:
    device = BrowserDeviceContext(
        device_id=UUID(device_id), workspace_id=UUID(workspace_id), name="e2e-test"
    )
    async with SessionLocal() as session:
        await bind_browser_agent_rls(
            session, device_id=UUID(device_id), workspace_id=UUID(workspace_id)
        )
        claimed = await author_service.claim_next_author_sync(session, device)
        assert claimed is not None
        payload = AuthorSyncCompleteIn(
            lease_id=claimed.lease_id,
            fencing_token=claimed.fencing_token,
            outcome="SUCCEEDED",
            items=[
                AuthorWorkItem(
                    work_id="7718419648505398651",
                    url="https://www.douyin.com/video/7718419648505398651",
                    title="双休我来了",
                    description="双休我来了",
                    duration_ms=9078,
                    stats={"likes": 3230, "comments": 35, "shares": 107, "saves": 183},
                    media={"video_url": "https://v9-dy-o.zjcdn.com/video.mp4"},
                )
            ],
            has_more=False,
        )
        await author_service.complete_author_sync(
            session, device, job_id=claimed.id, payload=payload
        )


async def _load_task(task_id: str) -> Task:
    async with privileged_worker_session() as session:
        task = await session.get(Task, UUID(task_id))
    assert task is not None
    return task


async def test_author_tracking_end_to_end(
    client: AsyncClient, workspace: dict, monkeypatch
) -> None:
    ws = workspace["id"]
    device_id, _ = await _pair(client, ws)
    await _account(client, ws, device_id)

    # 1) 添加作者（立即排一个 MANUAL 同步任务）
    created = await client.post(
        f"{API}/workspaces/{ws}/authors",
        json={"url": f"https://www.douyin.com/user/{AUTHOR_ID}"},
    )
    assert created.status_code == 201, created.text
    author_id = created.json()["id"]

    # 2) 模拟 browser-worker 领取并提交一页作品（带视频直链）
    await _complete_sync(ws, device_id)

    # 3) 作品可见、带最新快照
    works = await client.get(f"{API}/workspaces/{ws}/authors/{author_id}/works")
    assert works.status_code == 200, works.text
    items = works.json()["items"]
    assert len(items) == 1
    work = items[0]
    assert work["latest_stats"]["likes"] == 3230

    # 4) 追爆款 → 排 ingest_author_work
    chase = await client.post(
        f"{API}/workspaces/{ws}/authors/{author_id}/works/{work['id']}/chase"
    )
    assert chase.status_code == 202, chase.text
    report_id = chase.json()["report_id"]
    ingest_task = await _load_task(chase.json()["task_id"])
    assert ingest_task.task_type == "ingest_author_work"

    prompts: list[str] = []
    patch_legacy_recipe_model(monkeypatch, _fake_model(prompts))

    async def fake_download(urls):
        assert list(urls) == ["https://v9-dy-o.zjcdn.com/video.mp4"]
        return b"fake-douyin-video", "video/mp4"

    monkeypatch.setattr("xing.viral.handler.download_author_work_video", fake_download)

    fake_transcript = TranscriptResult(
        segments=[
            TranscriptSegment(0, 2500, "你收藏了几百个方法，为什么一个都没用上？"),
            TranscriptSegment(2500, 7000, "不是因为方法不好，而是收藏让你误以为自己在进步。"),
            TranscriptSegment(7000, 12000, "真正的改变，从删掉三个用不上的方法开始。"),
        ],
        language="zh",
        duration_ms=12000,
        provider="faster_whisper",
    )

    async def fake_transcribe(path: str) -> TranscriptResult:
        return fake_transcript

    monkeypatch.setattr("xing.viral.handler.transcribe_video_file", fake_transcribe)

    # 5) ingest_author_work → 视频入库 → 排 transcribe_viral_video
    ingest = get_handler("ingest_author_work")
    assert ingest is not None
    ingested = await ingest(TaskContext.from_task(ingest_task))

    report = (await client.get(f"{API}/workspaces/{ws}/viral-reports/{report_id}")).json()
    assert report["media_kind"] == "VIDEO"
    assert report["status"] == "QUEUED"
    assert report["video_task_id"] == ingested["video_task_id"]

    # 6) transcribe_viral_video → 字幕 → 排 viral_video_structure
    transcribe_task = await _load_task(ingested["video_task_id"])
    assert transcribe_task.task_type == "transcribe_viral_video"
    transcribe = get_handler("transcribe_viral_video")
    assert transcribe is not None
    transcribed = await transcribe(TaskContext.from_task(transcribe_task))
    assert transcribed["structure_task_id"]

    # 7) viral_video_structure → 结构卡 → 排 analyze_viral
    structure_task = await _load_task(transcribed["structure_task_id"])
    assert structure_task.task_type == "viral_video_structure"
    make_structure = get_handler("viral_video_structure")
    assert make_structure is not None
    structured = await make_structure(TaskContext.from_task(structure_task))
    assert structured["analyze_task_id"]

    # 8) analyze_viral → 基因卡 → 排 viral_angles
    analyze_task = await _load_task(structured["analyze_task_id"])
    assert analyze_task.task_type == "analyze_viral"
    analyze = get_handler("analyze_viral")
    assert analyze is not None
    analyzed = await analyze(TaskContext.from_task(analyze_task))
    assert analyzed["angles_task_id"]
    assert any("video_structure" in prompt for prompt in prompts)

    # 9) viral_angles → 3 个角度 → 排 generate_viral_draft
    angles_task = await _load_task(analyzed["angles_task_id"])
    assert angles_task.task_type == "viral_angles"
    make_angles = get_handler("viral_angles")
    assert make_angles is not None
    angled = await make_angles(TaskContext.from_task(angles_task))
    draft_task = await _load_task(angled["draft_task_id"])
    assert draft_task.task_type == "generate_viral_draft"

    # 10) generate_viral_draft → 成稿
    generate = get_handler("generate_viral_draft")
    assert generate is not None
    drafted = await generate(TaskContext.from_task(draft_task))

    final = (await client.get(f"{API}/workspaces/{ws}/viral-reports/{report_id}")).json()
    assert final["status"] == "DRAFT_READY"
    assert final["content_id"] == drafted["content_id"]
    # 参考数据缺失——这里只确认常量形状没被 fake 改掉（防复制粘贴错误）
    assert GENE_CARD["thesis"] and ANGLES and DRAFT["title"] and VIDEO_STRUCTURE["hook"]