"""评论采集（comment sync）：browser-agent 协议 → work_comments → 读接口。

走的是和 ``test_author_agent_routes.py`` 同一条路：配对设备 → 绑平台账号 → 建作者
→ 作者同步拿到作品 → 给作者排评论采集 → claim / heartbeat / complete → 读评论。
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.core.dev_identity import ensure_dev_identity
from xing.db.session import SessionLocal, bind_rls
from xing.schemas.author import AuthorCreateIn
from xing.services import author_service
from xing.sources.registry import get_capability

API = "/api/v1"
AUTHOR_ID = "MS4wLjABAAAA_comment_sync_test"
WORK_ID = "7718419648505398651"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"pytest-comment-{uuid4()}"})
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
        json={"device_name_hint": "comment-test"},
    )
    assert code.status_code == 201, code.text
    paired = await client.post(
        f"{API}/browser-agent/pair",
        json={
            "code": code.json()["code"],
            "device_name": "comment-test",
            "agent_version": "v1.1-test",
            "os": "win32",
            "capabilities": {"author_sync": ["douyin"], "comment_sync": ["douyin"]},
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


async def _create_author(workspace_id: str) -> UUID:
    identity = await ensure_dev_identity()
    assert identity is not None
    async with SessionLocal() as session:
        await bind_rls(session, user_id=identity.user_id, workspace_id=UUID(workspace_id))
        author = await author_service.create_tracked_author(
            session,
            workspace_id=UUID(workspace_id),
            user_id=identity.user_id,
            payload=AuthorCreateIn(url=f"https://www.douyin.com/user/{AUTHOR_ID}"),
        )
        return author.id


async def _sync_one_work(client: AsyncClient, headers: dict[str, str]) -> dict:
    """把作者同步跑完一次，落一条 author_work。"""
    claim = await client.post(f"{API}/browser-agent/author-sync/claim", headers=headers)
    assert claim.status_code == 200, claim.text
    job = claim.json()
    assert job is not None
    done = await client.post(
        f"{API}/browser-agent/author-sync/{job['id']}/complete",
        headers=headers,
        json={
            "lease_id": job["lease_id"],
            "fencing_token": job["fencing_token"],
            "outcome": "SUCCEEDED",
            "items": [
                {
                    "work_id": WORK_ID,
                    "url": f"https://www.douyin.com/video/{WORK_ID}",
                    "title": "双休我来了",
                    "stats": {"likes": 3230, "comments": 35, "shares": 107, "saves": 183},
                }
            ],
            "has_more": False,
        },
    )
    assert done.status_code == 200, done.text
    return done.json()


def test_capability_flags_comments_only_for_douyin() -> None:
    douyin = get_capability("douyin")
    wechat = get_capability("wechat_mp")
    assert douyin is not None and douyin.supports_comments is True
    assert wechat is not None and wechat.supports_comments is False


async def test_comment_sync_claim_heartbeat_complete(client: AsyncClient, workspace: dict) -> None:
    ws = workspace["id"]
    device_id, token = await _pair(client, ws)
    await _account(client, ws, device_id)
    author_id = await _create_author(ws)
    headers = {"Authorization": f"Bearer {token}"}
    await _sync_one_work(client, headers)

    # 打开评论采集：给最近 1 条作品排一个任务
    queued = await client.post(
        f"{API}/workspaces/{ws}/authors/{author_id}/comments/sync", params={"limit": 1}
    )
    assert queued.status_code == 202, queued.text
    assert queued.json()["queued"] == 1
    assert queued.json()["considered"] == 1

    author = await client.get(f"{API}/workspaces/{ws}/authors/{author_id}")
    assert author.json()["collect_comments"] is True

    claim = await client.post(f"{API}/browser-agent/comment-sync/claim", headers=headers)
    assert claim.status_code == 200, claim.text
    job = claim.json()
    assert job is not None
    assert job["platform_work_id"] == WORK_ID
    assert job["platform"] == "douyin"
    assert job["page_limit"] == 1
    assert job["fencing_token"] == 1
    assert job["account"]["profile_key"] == "douyin-main"

    hb = await client.post(
        f"{API}/browser-agent/comment-sync/{job['id']}/heartbeat",
        headers=headers,
        json={"lease_id": job["lease_id"], "fencing_token": job["fencing_token"]},
    )
    assert hb.status_code == 200, hb.text
    assert hb.json()["lease_expires_at"]

    done = await client.post(
        f"{API}/browser-agent/comment-sync/{job['id']}/complete",
        headers=headers,
        json={
            "lease_id": job["lease_id"],
            "fencing_token": job["fencing_token"],
            "outcome": "SUCCEEDED",
            "items": [
                {
                    "comment_id": "c1",
                    "text": "这个到底怎么落地？",
                    "like_count": 10,
                    "reply_count": 2,
                    "author_key": "a" * 32,
                },
                {"comment_id": "c2", "text": "学到了", "like_count": 3},
            ],
            "has_more": False,
        },
    )
    assert done.status_code == 200, done.text
    assert done.json()["state"] == "SUCCEEDED"
    assert done.json()["attempt_count"] == 1

    # 同一设备再领：没有未完成任务
    again = await client.post(f"{API}/browser-agent/comment-sync/claim", headers=headers)
    assert again.status_code == 200
    assert again.json() is None

    comments = await client.get(f"{API}/workspaces/{ws}/authors/{author_id}/comments")
    assert comments.status_code == 200, comments.text
    items = comments.json()
    assert [c["platform_comment_id"] for c in items] == ["c1", "c2"]  # 按赞数倒序
    assert items[0]["text"] == "这个到底怎么落地？"
    assert items[0]["like_count"] == 10
    assert items[0]["author_key"] == "a" * 32


async def test_recollect_updates_instead_of_duplicating(
    client: AsyncClient, workspace: dict
) -> None:
    ws = workspace["id"]
    device_id, token = await _pair(client, ws)
    await _account(client, ws, device_id)
    author_id = await _create_author(ws)
    headers = {"Authorization": f"Bearer {token}"}
    await _sync_one_work(client, headers)
    await client.post(
        f"{API}/workspaces/{ws}/authors/{author_id}/comments/sync", params={"limit": 1}
    )

    job = (await client.post(f"{API}/browser-agent/comment-sync/claim", headers=headers)).json()
    await client.post(
        f"{API}/browser-agent/comment-sync/{job['id']}/complete",
        headers=headers,
        json={
            "lease_id": job["lease_id"],
            "fencing_token": job["fencing_token"],
            "outcome": "SUCCEEDED",
            "items": [{"comment_id": "c1", "text": "第一版", "like_count": 1}],
            "has_more": False,
        },
    )

    # 再排一次（上一轮已 SUCCEEDED，不占唯一索引）→ 重采同一条 + 新的一条
    again = await client.post(
        f"{API}/workspaces/{ws}/authors/{author_id}/comments/sync", params={"limit": 1}
    )
    assert again.json()["queued"] == 1
    job2 = (await client.post(f"{API}/browser-agent/comment-sync/claim", headers=headers)).json()
    assert job2 is not None and job2["id"] != job["id"]
    await client.post(
        f"{API}/browser-agent/comment-sync/{job2['id']}/complete",
        headers=headers,
        json={
            "lease_id": job2["lease_id"],
            "fencing_token": job2["fencing_token"],
            "outcome": "SUCCEEDED",
            "items": [
                {"comment_id": "c1", "text": "第一版", "like_count": 99},
                {"comment_id": "c3", "text": "新评论", "like_count": 5},
            ],
            "has_more": False,
        },
    )

    comments = (
        await client.get(f"{API}/workspaces/{ws}/authors/{author_id}/comments")
    ).json()
    assert len(comments) == 2  # c1 更新，不重复；c3 新增
    by_id = {c["platform_comment_id"]: c for c in comments}
    assert by_id["c1"]["like_count"] == 99
    assert by_id["c3"]["text"] == "新评论"


async def test_comment_sync_failure_marks_account_auth_required(
    client: AsyncClient, workspace: dict
) -> None:
    ws = workspace["id"]
    device_id, token = await _pair(client, ws)
    account_id = await _account(client, ws, device_id)
    author_id = await _create_author(ws)
    headers = {"Authorization": f"Bearer {token}"}
    await _sync_one_work(client, headers)
    await client.post(
        f"{API}/workspaces/{ws}/authors/{author_id}/comments/sync", params={"limit": 1}
    )

    job = (await client.post(f"{API}/browser-agent/comment-sync/claim", headers=headers)).json()
    done = await client.post(
        f"{API}/browser-agent/comment-sync/{job['id']}/complete",
        headers=headers,
        json={
            "lease_id": job["lease_id"],
            "fencing_token": job["fencing_token"],
            "outcome": "FAILED",
            "error_code": "DOUYIN_AUTH_REQUIRED",
            "error_message": "抖音需要登录",
        },
    )
    assert done.status_code == 200, done.text
    assert done.json()["state"] == "FAILED"

    accounts = await client.get(f"{API}/workspaces/{ws}/platform-accounts")
    assert accounts.status_code == 200
    account = next(a for a in accounts.json() if a["id"] == account_id)
    assert account["status"] == "AUTH_REQUIRED"


async def test_new_work_auto_enqueues_comment_sync_when_enabled(
    client: AsyncClient, workspace: dict
) -> None:
    """collect_comments 开：作者同步带来新作品 → 自动给新作品排评论采集。"""
    ws = workspace["id"]
    device_id, token = await _pair(client, ws)
    await _account(client, ws, device_id)
    author_id = await _create_author(ws)
    headers = {"Authorization": f"Bearer {token}"}
    await _sync_one_work(client, headers)

    # 打开评论采集并把已经排上的那条任务消费掉
    await client.post(
        f"{API}/workspaces/{ws}/authors/{author_id}/comments/sync", params={"limit": 1}
    )
    first = (await client.post(f"{API}/browser-agent/comment-sync/claim", headers=headers)).json()
    assert first is not None
    await client.post(
        f"{API}/browser-agent/comment-sync/{first['id']}/complete",
        headers=headers,
        json={
            "lease_id": first["lease_id"],
            "fencing_token": first["fencing_token"],
            "outcome": "SUCCEEDED",
            "items": [{"comment_id": "c1", "text": "旧作品下的一条评论"}],
            "has_more": False,
        },
    )

    # 再同步一次作者：带回一条全新作品
    sync = await client.post(f"{API}/workspaces/{ws}/authors/{author_id}/sync")
    assert sync.status_code == 202, sync.text
    aclaim = await client.post(f"{API}/browser-agent/author-sync/claim", headers=headers)
    ajob = aclaim.json()
    assert ajob is not None
    done = await client.post(
        f"{API}/browser-agent/author-sync/{ajob['id']}/complete",
        headers=headers,
        json={
            "lease_id": ajob["lease_id"],
            "fencing_token": ajob["fencing_token"],
            "outcome": "SUCCEEDED",
            "items": [
                {
                    "work_id": "7718419648505399999",
                    "url": "https://www.douyin.com/video/7718419648505399999",
                    "title": "新作品",
                }
            ],
            "has_more": False,
        },
    )
    assert done.status_code == 200, done.text

    # 新作品已经自动排上评论采集
    auto = await client.post(f"{API}/browser-agent/comment-sync/claim", headers=headers)
    assert auto.status_code == 200, auto.text
    job = auto.json()
    assert job is not None
    assert job["platform_work_id"] == "7718419648505399999"


async def test_comment_claim_requires_device_token(client: AsyncClient) -> None:
    response = await client.post(f"{API}/browser-agent/comment-sync/claim")
    assert response.status_code == 401


async def test_comments_list_unknown_author_is_404(client: AsyncClient, workspace: dict) -> None:
    response = await client.get(
        f"{API}/workspaces/{workspace['id']}/authors/{uuid4()}/comments"
    )
    assert response.status_code == 404
    assert response.json()["code"] == "AUTHOR_NOT_FOUND"
