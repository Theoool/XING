"""配图链路：槽位、素材库检索、候选选择。"""

from __future__ import annotations

import io
import zipfile
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from PIL import Image
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.content import segments as segment_tools
from xing.core.config import settings
from xing.core.errors import ApiError
from xing.db.worker import privileged_worker_session
from xing.media.base import MediaError
from xing.media.fetch import fetch_remote_image
from xing.models.media import MediaAsset
from xing.models.task import Task
from xing.services import illustration_service
from xing.storage import get_storage, sha256_hex
from xing.worker import runner

API = "/api/v1"

BODY = "\n\n".join(
    [
        "周末去超市，挑了一块不错的五花肉。回家切好、焯水、炒糖色，锅里咕嘟咕嘟冒着热气，"
        "满屋子都是酱香。这种香气是真实的。",
        "但我最近很少做饭了。不是没时间，而是没心力。年初设定的健身计划，打卡记录停在三月。"
        "书架上的书，书签还夹在第一章。",
        "数据不会撒谎，虽然它很冷血。12.4% 的职场人处于高度职业倦怠状态，"
        "近三成的人失去了胜任感。",
        "很多人觉得，坚持是因为热爱。其实更多时候，坚持是因为恐惧。恐惧落后，恐惧被替代。",
        "当然，我也知道，并非所有人的坚持都源于恐惧。对于部分高自主权的岗位，"
        "长期主义确实是一种有效的战略工具。",
        "直到有一天，我发现那块五花肉凉了。油凝在表面，腥味隐隐透出。我把它倒进了垃圾桶。"
        "那一刻，我没有感到愧疚。我感到一种轻盈。回到便利店门口，风有点大，手里的关东煮还热着。",
    ]
)


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"pytest-media-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


async def _create_content(client: AsyncClient, workspace_id: str) -> dict:
    response = await client.post(
        f"{API}/workspaces/{workspace_id}/contents",
        json={"title": "长期主义的陷阱", "content_type": "ARTICLE", "body": BODY},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _png_bytes() -> bytes:
    seed = uuid4().int
    image = Image.new("RGB", (80, 45), (seed % 255, (seed >> 8) % 255, (seed >> 16) % 255))
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


async def _seed_asset(
    workspace_id: str, *, caption: str, tags: list[str] | None = None
) -> UUID:
    data = _png_bytes()
    key = f"pytest-media/{uuid4()}.png"
    thumb = f"pytest-media/{uuid4()}-thumb.png"
    storage = get_storage()
    await storage.put(key, data, content_type="image/png")
    await storage.put(thumb, data, content_type="image/png")
    async with privileged_worker_session() as session:
        asset = MediaAsset(
            workspace_id=UUID(workspace_id),
            provider="upload",
            storage_key=key,
            thumb_key=thumb,
            mime="image/png",
            width=80,
            height=45,
            bytes=len(data),
            sha256=sha256_hex(data),
            source_type="UPLOAD",
            license_type="OWNED",
            caption=caption,
            alt_text=caption,
            tags=tags or [],
        )
        session.add(asset)
        await session.commit()
        return asset.id


async def test_media_library_search_and_delete(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    asset_id = await _seed_asset(
        workspace_id, caption="厨房里的五花肉，锅里冒着热气", tags=["厨房", "五花肉"]
    )

    response = await client.get(
        f"{API}/workspaces/{workspace_id}/media", params={"query": "五花肉"}
    )
    assert response.status_code == 200, response.text
    rows = response.json()
    assert any(row["id"] == str(asset_id) for row in rows)
    assert rows[0]["url"], "应返回本地 MinIO 预签名地址"

    response = await client.delete(f"{API}/workspaces/{workspace_id}/media/{asset_id}")
    assert response.status_code == 204, response.text

    response = await client.get(
        f"{API}/workspaces/{workspace_id}/media", params={"query": "五花肉"}
    )
    assert response.status_code == 200
    assert all(row["id"] != str(asset_id) for row in response.json())


async def test_illustration_plan_and_library_attach(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    content = await _create_content(client, workspace_id)
    content_id = content["id"]

    response = await client.post(
        f"{API}/workspaces/{workspace_id}/contents/{content_id}/illustrations/run",
        json={"max_inline": 2, "auto_attach": True},
    )
    assert response.status_code == 202, response.text

    first = await runner.claim_and_run(
        worker_id="pytest-illustrator", workspace_id=UUID(workspace_id)
    )
    assert first is not None, "illustrate_content 任务没有被执行"

    async with privileged_worker_session() as session:
        slot_tasks = list(
            (
                await session.execute(
                    select(Task).where(
                        Task.workspace_id == UUID(workspace_id),
                        Task.task_type == "illustrate_slot",
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(slot_tasks) == 3
    # 槽位串行：只有第一个 READY，后两个等前一个成功后才被触发器推进。
    assert sum(task.status == "READY" for task in slot_tasks) == 1
    assert sum(task.status == "PENDING" for task in slot_tasks) == 2

    response = await client.get(
        f"{API}/workspaces/{workspace_id}/contents/{content_id}/illustrations"
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    slots = payload["slots"]
    assert len(slots) == 3
    cover = next(slot for slot in slots if slot["role"] == "COVER")
    assert cover["anchor_segment_index"] is None
    assert all(slot["role"] == "COVER" or slot["anchor_segment_hash"] for slot in slots)

    segments = segment_tools.split(BODY)
    cover_query = " ".join(segments[0].text.split())[:40]
    await _seed_asset(
        workspace_id,
        caption=cover_query,
        tags=["厨房", "五花肉", "热气"],
    )
    inline_query = " ".join(segments[1].text.split())[:40]
    await _seed_asset(
        workspace_id,
        caption=inline_query,
        tags=["健身", "书", "房间"],
    )

    # 依次执行三个槽位任务；封面槽位应命中素材库并自动选中。
    for _ in range(3):
        outcome = await runner.claim_and_run(
            worker_id="pytest-illustrator", workspace_id=UUID(workspace_id)
        )
        if outcome is None:
            break

    response = await client.get(
        f"{API}/workspaces/{workspace_id}/contents/{content_id}/illustrations"
    )
    assert response.status_code == 200
    refreshed = response.json()
    cover = next(slot for slot in refreshed["slots"] if slot["role"] == "COVER")
    assert cover["status"] == "SELECTED"
    assert cover["selected_candidate_id"]
    assert cover["candidates"]
    assert cover["candidates"][0]["source_type"] == "LIBRARY"
    assert cover["candidates"][0]["media"]["license_type"] == "OWNED"

    response = await client.get(
        f"{API}/workspaces/{workspace_id}/contents/{content_id}/illustrations/export"
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        names = set(archive.namelist())
        assert "article.md" in names
        assert "manifest.json" in names
        assert "images/cover.png" in names
        article = archive.read("article.md").decode()
        assert "images/inline_01.png" in article
        manifest = archive.read("manifest.json").decode()
        assert "images/cover.png" in manifest

    candidate_id = cover["candidates"][0]["id"]
    response = await client.post(
        f"{API}/workspaces/{workspace_id}/illustration-candidates/{candidate_id}/reject"
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "CANDIDATES_READY"


def test_plan_rejects_duplicate_anchor() -> None:
    segments = segment_tools.split(BODY)
    from xing.schemas.illustration import IllustrationPlan, PlannedSlot

    plan = IllustrationPlan(
        slots=[
            PlannedSlot(
                role="COVER",
                purpose="封面",
                visual_brief="厨房",
                search_queries=["kitchen"],
            ),
            PlannedSlot(
                role="INLINE",
                anchor_segment_index=1,
                anchor_segment_hash=segments[1].hash,
                purpose="内文1",
                visual_brief="房间",
                search_queries=["room"],
            ),
            PlannedSlot(
                role="INLINE",
                anchor_segment_index=1,
                anchor_segment_hash=segments[1].hash,
                purpose="内文2",
                visual_brief="房间",
                search_queries=["room"],
            ),
        ]
    )
    with pytest.raises(ApiError):
        illustration_service._normalize_plan(plan, segments)


async def test_remote_fetch_blocks_loopback() -> None:
    with pytest.raises(MediaError):
        await fetch_remote_image("http://127.0.0.1/secret.png")



def test_plan_fills_search_brief_from_visual_brief() -> None:
    from xing.schemas.illustration import IllustrationPlan, PlannedSlot

    segments = segment_tools.split(BODY)
    plan = IllustrationPlan(
        slots=[
            PlannedSlot(
                role="COVER",
                purpose="封面",
                visual_brief="铸铁锅、红烧肉、热气、暖光",
                search_queries=["braised pork"],
            ),
            PlannedSlot(
                role="INLINE",
                anchor_segment_index=1,
                anchor_segment_hash=segments[1].hash,
                purpose="内文1",
                visual_brief="瑜伽垫、哑铃、书、手机",
                search_queries=["gym"],
            ),
            PlannedSlot(
                role="INLINE",
                anchor_segment_index=3,
                anchor_segment_hash=segments[3].hash,
                purpose="内文2",
                visual_brief="深夜办公室、疲惫的人、冷白灯光",
                search_queries=["office"],
            ),
        ]
    )
    normalized = illustration_service._normalize_plan(plan, segments)
    assert all(slot.search_brief == slot.visual_brief for slot in normalized)
