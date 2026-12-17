"""工作区生命周期、成员离开与邀请细节的接口测试。

覆盖本次补齐的租户管理缺口：

- 邮箱未验证时不能邀请成员，也不能创建第二个工作区；
- VIEWER 不能改名或归档工作区（应用层拒绝）；
- 归档工作区仍可在详情 / 列表里看见，但业务接口统一返回 410，
  OWNER 可以恢复；归档期间邀请不能被消费，恢复后仍可用；
- 只有 OWNER 能删除工作区，且「先归档再删除」可走通；
- 任意成员可离开工作区，但最后一个 OWNER 不能离开；
- 过期邀请从列表隐藏，同邮箱可重新邀请；重发会轮换 token；
- 退出其他所有设备但保留当前会话；
- 新增 RLS 写守卫同样在库层拦住 VIEWER（以 recommendation_events 为例）。
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.cache.redis import get_redis
from xing.core.config import settings
from xing.main import app

API = "/api/v1"
DOMAIN = "wsflow.io"


@pytest.fixture
async def anon():
    """未登录（或另一个账号）的客户端。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as instance:
        yield instance


@pytest.fixture(autouse=True)
async def _clear_ratelimit():
    redis = get_redis()
    keys = [key async for key in redis.scan_iter("rl:*")]
    if keys:
        await redis.delete(*keys)
    yield


@pytest.fixture
async def cleanup():
    """删掉本文件创建的账号及其工作区。"""
    yield
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(
            text(
                "delete from workspaces where created_by in "
                "(select id from users where email like :pattern)"
            ),
            {"pattern": f"%@{DOMAIN}"},
        )
        await conn.execute(
            text("delete from users where email like :pattern"), {"pattern": f"%@{DOMAIN}"}
        )
    await admin.dispose()


def _email(prefix: str = "user") -> str:
    return f"{prefix}-{uuid4().hex[:12]}@{DOMAIN}"


async def _register(client: AsyncClient, email: str, password: str = "strong-password-2026"):
    return await client.post(
        f"{API}/auth/register",
        json={"email": email, "password": password, "display_name": "测试用户"},
    )


async def _verify_email(client: AsyncClient, email: str) -> None:
    mailbox = await client.get(f"{API}/dev/mailbox")
    assert mailbox.status_code == 200
    letter = next(
        item for item in mailbox.json() if item["to"] == email and "/verify-email" in item["text"]
    )
    token = letter["text"].split("token=")[1].split()[0]
    verified = await client.post(f"{API}/auth/verify-email", json={"token": token})
    assert verified.status_code == 200, verified.text


async def _sql(sql: str, params: dict[str, object] | None = None) -> None:
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    try:
        async with admin.begin() as conn:
            await conn.execute(text(sql), params or {})
    finally:
        await admin.dispose()


async def _set_role(workspace_id: str, user_id: str, role: str) -> None:
    await _sql(
        "update workspace_members set role = :role where workspace_id = :ws and user_id = :uid",
        {"role": role, "ws": workspace_id, "uid": user_id},
    )


async def _make_owner(client: AsyncClient, prefix: str = "owner") -> tuple[str, dict, str, str]:
    """注册一个已验证邮箱的 OWNER，返回 (email, body, workspace_id, user_id)。"""
    email = _email(prefix)
    body = (await _register(client, email)).json()
    await _verify_email(client, email)
    return (
        email,
        body,
        body["workspaces"][0]["id"],
        body["user"]["id"],
    )


async def _create_invite(
    client: AsyncClient, workspace_id: str, email: str, role: str = "EDITOR"
) -> tuple[str, str]:
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/invites",
        json={"email": email, "role": role},
    )
    assert created.status_code == 201, created.text
    payload = created.json()
    return payload["invite"]["id"], payload["link"].split("token=")[1]


# ---------------------------------------------------------------- 邮箱验证准入


async def test_unverified_email_blocks_invite_and_second_workspace(
    client: AsyncClient, cleanup: None
) -> None:
    email = _email("unverified")
    body = (await _register(client, email)).json()
    workspace_id = body["workspaces"][0]["id"]

    blocked_ws = await client.post(f"{API}/workspaces", json={"name": "第二个工作区"})
    assert blocked_ws.status_code == 403, blocked_ws.text
    assert blocked_ws.json()["code"] == "EMAIL_NOT_VERIFIED"

    blocked_invite = await client.post(
        f"{API}/workspaces/{workspace_id}/invites",
        json={"email": _email("target"), "role": "VIEWER"},
    )
    assert blocked_invite.status_code == 403, blocked_invite.text
    assert blocked_invite.json()["code"] == "EMAIL_NOT_VERIFIED"

    await _verify_email(client, email)

    created_ws = await client.post(f"{API}/workspaces", json={"name": "第二个工作区"})
    assert created_ws.status_code == 201, created_ws.text
    assert created_ws.json()["name"] == "第二个工作区"

    created_invite = await client.post(
        f"{API}/workspaces/{workspace_id}/invites",
        json={"email": _email("target"), "role": "VIEWER"},
    )
    assert created_invite.status_code == 201, created_invite.text


# ---------------------------------------------------------------- 归档 / 恢复 / 删除


async def test_viewer_cannot_patch_or_archive_workspace(client: AsyncClient, cleanup: None) -> None:
    _email_owner, _body, workspace_id, user_id = await _make_owner(client, "viewerpatch")
    await _set_role(workspace_id, user_id, "VIEWER")

    rename = await client.patch(f"{API}/workspaces/{workspace_id}", json={"name": "改名"})
    assert rename.status_code == 403, rename.text
    assert rename.json()["code"] == "FORBIDDEN"

    archive = await client.patch(f"{API}/workspaces/{workspace_id}", json={"status": "ARCHIVED"})
    assert archive.status_code == 403, archive.text
    assert archive.json()["code"] == "FORBIDDEN"

    detail = await client.get(f"{API}/workspaces/{workspace_id}")
    assert detail.status_code == 200
    assert detail.json()["status"] == "ACTIVE"


async def test_archive_hides_from_me_and_blocks_business_endpoints(
    client: AsyncClient, cleanup: None
) -> None:
    _email_owner, _body, workspace_id, _user_id = await _make_owner(client, "archive")

    archived = await client.patch(f"{API}/workspaces/{workspace_id}", json={"status": "ARCHIVED"})
    assert archived.status_code == 200, archived.text
    assert archived.json()["status"] == "ARCHIVED"

    # 详情仍可读，列表默认隐藏、带 include_archived 可见。
    detail = await client.get(f"{API}/workspaces/{workspace_id}")
    assert detail.status_code == 200
    assert detail.json()["status"] == "ARCHIVED"

    default_list = await client.get(f"{API}/workspaces")
    assert default_list.status_code == 200
    assert all(item["id"] != workspace_id for item in default_list.json())

    with_archived = await client.get(f"{API}/workspaces?include_archived=true")
    assert any(
        item["id"] == workspace_id and item["status"] == "ARCHIVED" for item in with_archived.json()
    )

    me = await client.get(f"{API}/auth/me")
    assert all(item["id"] != workspace_id for item in me.json()["workspaces"])

    # 所有租户上下文业务入口统一 410。
    blocked = await client.get(f"{API}/workspaces/{workspace_id}/contents")
    assert blocked.status_code == 410, blocked.text
    assert blocked.json()["code"] == "WORKSPACE_ARCHIVED"

    restore = await client.patch(f"{API}/workspaces/{workspace_id}", json={"status": "ACTIVE"})
    assert restore.status_code == 200, restore.text
    assert (await client.get(f"{API}/workspaces/{workspace_id}/contents")).status_code == 200


async def test_archive_blocks_accept_invite_until_restored(
    client: AsyncClient, anon: AsyncClient, cleanup: None
) -> None:
    _email_owner, _body, workspace_id, _user_id = await _make_owner(client, "archiveinv")
    invitee_email = _email("archiveinvitee")
    _invite_id, token = await _create_invite(client, workspace_id, invitee_email)

    archived = await client.patch(f"{API}/workspaces/{workspace_id}", json={"status": "ARCHIVED"})
    assert archived.status_code == 200, archived.text

    await _register(anon, invitee_email)
    blocked = await anon.post(f"{API}/invites/{token}/accept")
    assert blocked.status_code == 410, blocked.text
    assert blocked.json()["code"] == "WORKSPACE_ARCHIVED"

    # 归档期间不消费邀请；恢复后同一张邀请仍然可用。
    restored = await client.patch(f"{API}/workspaces/{workspace_id}", json={"status": "ACTIVE"})
    assert restored.status_code == 200, restored.text
    accepted = await anon.post(f"{API}/invites/{token}/accept")
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["outcome"] == "JOINED"


async def test_delete_workspace_owner_only_and_after_archive(
    client: AsyncClient, anon: AsyncClient, cleanup: None
) -> None:
    _email_owner, _body, _default_ws, user_id = await _make_owner(client, "delete")

    created = await client.post(f"{API}/workspaces", json={"name": "待删除"})
    assert created.status_code == 201, created.text
    workspace_id = created.json()["id"]

    # 非成员访问不到（不区分不存在与无权）。
    other_email = _email("deleteother")
    await _register(anon, other_email)
    outsider = await anon.delete(f"{API}/workspaces/{workspace_id}")
    assert outsider.status_code == 404, outsider.text

    # ADMIN 不能删除。
    await _set_role(workspace_id, user_id, "ADMIN")
    denied = await client.delete(f"{API}/workspaces/{workspace_id}")
    assert denied.status_code == 403, denied.text
    assert denied.json()["code"] == "FORBIDDEN"

    # 恢复 OWNER，先归档再删除应走通。
    await _set_role(workspace_id, user_id, "OWNER")
    archived = await client.patch(f"{API}/workspaces/{workspace_id}", json={"status": "ARCHIVED"})
    assert archived.status_code == 200, archived.text

    deleted = await client.delete(f"{API}/workspaces/{workspace_id}")
    assert deleted.status_code == 204, deleted.text

    gone = await client.get(f"{API}/workspaces/{workspace_id}")
    assert gone.status_code == 404
    listed = await client.get(f"{API}/workspaces?include_archived=true")
    assert all(item["id"] != workspace_id for item in listed.json())


# ---------------------------------------------------------------- 离开工作区


async def test_leave_workspace_and_last_owner_protection(
    client: AsyncClient, anon: AsyncClient, cleanup: None
) -> None:
    _email_owner, _body, workspace_id, _user_id = await _make_owner(client, "leave")

    last_owner = await client.post(f"{API}/workspaces/{workspace_id}/leave")
    assert last_owner.status_code == 409, last_owner.text
    assert last_owner.json()["code"] == "LAST_OWNER"

    invitee_email = _email("leaveinvitee")
    _invite_id, token = await _create_invite(client, workspace_id, invitee_email)
    await _register(anon, invitee_email)
    accepted = await anon.post(f"{API}/invites/{token}/accept")
    assert accepted.status_code == 200, accepted.text

    left = await anon.post(f"{API}/workspaces/{workspace_id}/leave")
    assert left.status_code == 204, left.text
    assert (await anon.get(f"{API}/workspaces/{workspace_id}/contents")).status_code == 404

    again = await anon.post(f"{API}/workspaces/{workspace_id}/leave")
    assert again.status_code == 404, again.text
    assert again.json()["code"] == "MEMBER_NOT_FOUND"


# ---------------------------------------------------------------- 邀请过期 / 重发


async def test_invite_expiry_cleanup_and_resend_rotate_token(
    client: AsyncClient, anon: AsyncClient, cleanup: None
) -> None:
    _email_owner, _body, workspace_id, _user_id = await _make_owner(client, "invite")
    invitee_email = _email("inviteetarget")

    invite_id, token1 = await _create_invite(client, workspace_id, invitee_email, "EDITOR")

    # 同邮箱重复邀请撞 pending 唯一约束。
    duplicate = await client.post(
        f"{API}/workspaces/{workspace_id}/invites",
        json={"email": invitee_email, "role": "EDITOR"},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "INVITE_PENDING"

    resent = await client.post(f"{API}/workspaces/{workspace_id}/invites/{invite_id}/resend")
    assert resent.status_code == 200, resent.text
    token2 = resent.json()["link"].split("token=")[1]
    assert token2 != token1

    # 旧链接在重发后立刻失效。
    await _register(anon, invitee_email)
    old_link = await anon.post(f"{API}/invites/{token1}/accept")
    assert old_link.status_code == 404
    assert old_link.json()["code"] == "INVITE_NOT_FOUND"

    # 过期邀请不出现在列表；同邮箱重新邀请会把过期 pending 撤销后重建。
    await _sql(
        "update workspace_invites set expires_at = now() - interval '1 hour' where id = :id",
        {"id": invite_id},
    )
    listed = await client.get(f"{API}/workspaces/{workspace_id}/invites")
    assert all(item["id"] != invite_id for item in listed.json())

    recreated = await client.post(
        f"{API}/workspaces/{workspace_id}/invites",
        json={"email": invitee_email, "role": "ADMIN"},
    )
    assert recreated.status_code == 201, recreated.text
    new_id = recreated.json()["invite"]["id"]
    token3 = recreated.json()["link"].split("token=")[1]

    accepted = await anon.post(f"{API}/invites/{token3}/accept")
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["outcome"] == "JOINED"
    assert accepted.json()["role"] == "ADMIN"

    # 已接受的邀请不能重发。
    resend_after_accept = await client.post(
        f"{API}/workspaces/{workspace_id}/invites/{new_id}/resend"
    )
    assert resend_after_accept.status_code == 404


# ---------------------------------------------------------------- 会话


async def test_revoke_all_sessions_keeps_current(
    client: AsyncClient, anon: AsyncClient, cleanup: None
) -> None:
    email = _email("revokeall")
    await _register(client, email)

    login = await anon.post(
        f"{API}/auth/login",
        json={"email": email, "password": "strong-password-2026"},
    )
    assert login.status_code == 200, login.text
    assert (await anon.get(f"{API}/auth/me")).status_code == 200

    revoked = await client.post(f"{API}/auth/sessions/revoke-all")
    assert revoked.status_code == 204, revoked.text

    assert (await client.get(f"{API}/auth/me")).status_code == 200
    assert (await anon.get(f"{API}/auth/me")).status_code == 401


# ---------------------------------------------------------------- RLS 写守卫


async def test_new_rls_guard_blocks_viewer_write_on_recommendation_events(
    client: AsyncClient, cleanup: None
) -> None:
    _email_owner, _body, workspace_id, user_id = await _make_owner(client, "rlsnew")
    await _set_role(workspace_id, user_id, "VIEWER")

    app_engine = create_async_engine(settings.database_url, poolclass=NullPool)
    try:
        async with app_engine.begin() as conn:
            await conn.execute(
                text(
                    "select set_config('app.user_id', :uid, true),"
                    "       set_config('app.workspace_id', :ws, true)"
                ),
                {"uid": user_id, "ws": workspace_id},
            )
            with pytest.raises(DBAPIError):
                await conn.execute(
                    text(
                        "insert into recommendation_events "
                        "(workspace_id, kind, source, item_key, dedupe_key) "
                        "values (:ws, 'IMPRESSION', 'ASSET', 'item-1', 'viewer-guard-test')"
                    ),
                    {"ws": workspace_id},
                )
    finally:
        await app_engine.dispose()
