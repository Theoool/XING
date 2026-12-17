"""认证与授权的接口测试。

覆盖的是「真的会出事」的几条：

1. 未登录不能碰业务接口（认证不是装饰）。
2. 密码错误与邮箱不存在返回同一个错误码（不可枚举）。
3. 改密后其他设备失效、当前设备保留（否则用户改完密码自己也被踢出去）。
4. 重置密码后全部会话失效（账号可能已经外泄）。
5. 登录失败连续 5 次后限流（暴力破解的成本）。
6. 角色映射：VIEWER 没有写权限（授权不是只有 RLS）。

不覆盖 GitHub OAuth 的真实回调：它依赖外网，且在 CI 里不可复现。
那条路径的关键判断（已验证邮箱、账号归并）有单元测试的价值，但没有
「跑一次 GitHub 授权」的等价物 —— 手工验证一次比写一个 mock 全流程更诚实。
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
from xing.core.authz import Perm, has_permission
from xing.core.config import settings
from xing.main import app

API = "/api/v1"
DOMAIN = "authtest.io"


@pytest.fixture
async def anon():
    """未登录的客户端。Cookie 由服务端下发，所以每个用例都要新开一个。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as instance:
        yield instance


@pytest.fixture(autouse=True)
async def _clear_ratelimit():
    """限流用 Redis 存计数，用例之间不清会互相污染。

    尤其是 IP 维度：所有用例都来自 127.0.0.1，跑到第 20 次登录时
    会突然集体 429，而失败的用例看起来和限流毫无关系。
    """
    redis = get_redis()
    keys = [key async for key in redis.scan_iter("rl:*")]
    if keys:
        await redis.delete(*keys)
    yield


@pytest.fixture
async def cleanup():
    """删掉本文件创建的账号，避免开发库越跑越脏。

    users.created_by 是 RESTRICT，所以要先删工作区再删用户。
    """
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


async def _register(anon: AsyncClient, email: str, password: str = "strong-password-2026"):
    return await anon.post(
        f"{API}/auth/register",
        json={"email": email, "password": password, "display_name": "测试用户"},
    )


async def _verify_email(anon: AsyncClient, email: str) -> None:
    """从 dev 邮箱里取出该账号最新的验证链接并完成验证。"""
    mailbox = await anon.get(f"{API}/dev/mailbox")
    assert mailbox.status_code == 200
    letter = next(
        item for item in mailbox.json() if item["to"] == email and "/verify-email" in item["text"]
    )
    token = letter["text"].split("token=")[1].split()[0]
    verified = await anon.post(f"{API}/auth/verify-email", json={"token": token})
    assert verified.status_code == 200, verified.text


# ---------------------------------------------------------------- 注册


async def test_register_creates_workspace_and_logs_in(anon: AsyncClient, cleanup: None) -> None:
    email = _email("reg")
    response = await _register(anon, email)
    assert response.status_code == 201, response.text

    body = response.json()
    assert body["user"]["email"] == email
    assert body["user"]["email_verified_at"] is None
    assert len(body["workspaces"]) == 1
    assert body["workspaces"][0]["role"] == "OWNER"
    assert "content:write" in body["workspaces"][0]["permissions"]

    # 注册即登录：cookie 已经种下，能直接读业务接口。
    workspace_id = body["workspaces"][0]["id"]
    listed = await anon.get(f"{API}/workspaces/{workspace_id}/contents")
    assert listed.status_code == 200, listed.text


async def test_register_rejects_duplicate_email(anon: AsyncClient, cleanup: None) -> None:
    email = _email("dup")
    assert (await _register(anon, email)).status_code == 201

    again = await _register(anon, email)
    assert again.status_code == 409
    assert again.json()["code"] == "EMAIL_TAKEN"


async def test_register_rejects_weak_password(anon: AsyncClient, cleanup: None) -> None:
    short = await _register(anon, _email("weak"), password="abc123")
    assert short.status_code == 422
    assert short.json()["code"] == "WEAK_PASSWORD"
    assert short.json()["details"]["reason"] == "TOO_SHORT"

    digits = await _register(anon, _email("digits"), password="1234567890123")
    assert digits.status_code == 422
    assert digits.json()["details"]["reason"] == "ALL_DIGITS"


# ---------------------------------------------------------------- 登录


async def test_login_wrong_password_and_unknown_email_are_indistinguishable(
    anon: AsyncClient, cleanup: None
) -> None:
    email = _email("login")
    await _register(anon, email)

    wrong = await anon.post(
        f"{API}/auth/login", json={"email": email, "password": "wrong-password-1"}
    )
    unknown = await anon.post(
        f"{API}/auth/login",
        json={"email": _email("ghost"), "password": "wrong-password-1"},
    )

    # 状态码、错误码、文案三者都相同 —— 任何一处不同都是可枚举信号。
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["code"] == unknown.json()["code"] == "INVALID_CREDENTIALS"
    assert wrong.json()["detail"] == unknown.json()["detail"]


async def test_login_succeeds_and_returns_me(anon: AsyncClient, cleanup: None) -> None:
    email = _email("ok")
    await _register(anon, email)
    await anon.post(f"{API}/auth/logout")

    response = await anon.post(
        f"{API}/auth/login", json={"email": email, "password": "strong-password-2026"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["user"]["email"] == email
    assert settings.session_cookie_name in response.headers.get("set-cookie", "")


async def test_login_is_rate_limited_after_five_failures(anon: AsyncClient, cleanup: None) -> None:
    email = _email("brute")
    await _register(anon, email)

    for _ in range(5):
        attempt = await anon.post(
            f"{API}/auth/login", json={"email": email, "password": "wrong-password-1"}
        )
        assert attempt.status_code == 401

    blocked = await anon.post(
        f"{API}/auth/login", json={"email": email, "password": "wrong-password-1"}
    )
    assert blocked.status_code == 429
    assert blocked.json()["code"] == "RATE_LIMITED"


# ---------------------------------------------------------------- 会话


async def test_business_api_requires_session(anon: AsyncClient) -> None:
    response = await anon.get(f"{API}/workspaces/{uuid4()}/contents")
    assert response.status_code == 401
    assert response.json()["code"] == "UNAUTHENTICATED"


async def test_logout_revokes_current_session(anon: AsyncClient, cleanup: None) -> None:
    email = _email("logout")
    body = (await _register(anon, email)).json()
    workspace_id = body["workspaces"][0]["id"]

    assert (await anon.get(f"{API}/workspaces/{workspace_id}/contents")).status_code == 200
    assert (await anon.post(f"{API}/auth/logout")).status_code == 204
    assert (await anon.get(f"{API}/workspaces/{workspace_id}/contents")).status_code == 401


async def test_change_password_kicks_other_sessions_but_keeps_current(
    client: AsyncClient, anon: AsyncClient, cleanup: None
) -> None:
    email = _email("pwd")
    await _register(client, email)
    # 第二个设备
    await anon.post(f"{API}/auth/login", json={"email": email, "password": "strong-password-2026"})
    assert (await anon.get(f"{API}/auth/me")).status_code == 200

    changed = await client.post(
        f"{API}/auth/password",
        json={"current_password": "strong-password-2026", "new_password": "another-strong-2026"},
    )
    assert changed.status_code == 204, changed.text

    # 当前设备保留
    assert (await client.get(f"{API}/auth/me")).status_code == 200
    # 另一个设备被踢
    assert (await anon.get(f"{API}/auth/me")).status_code == 401

    # 旧密码不能再登录
    relogin = await anon.post(
        f"{API}/auth/login", json={"email": email, "password": "strong-password-2026"}
    )
    assert relogin.status_code == 401


async def test_sessions_list_marks_current(client: AsyncClient, cleanup: None) -> None:
    email = _email("sessions")
    await _register(client, email)

    response = await client.get(f"{API}/auth/sessions")
    assert response.status_code == 200
    rows = response.json()
    assert len(rows) >= 1
    assert sum(1 for row in rows if row["current"]) == 1


# ---------------------------------------------------------------- 找回密码


async def test_forgot_password_is_silent_for_unknown_email(anon: AsyncClient) -> None:
    response = await anon.post(f"{API}/auth/forgot-password", json={"email": _email("nobody")})
    assert response.status_code == 202


async def test_password_reset_flow_via_dev_mailbox(
    client: AsyncClient, anon: AsyncClient, cleanup: None
) -> None:
    email = _email("reset")
    await _register(client, email)

    assert (
        await anon.post(f"{API}/auth/forgot-password", json={"email": email})
    ).status_code == 202

    mailbox = await anon.get(f"{API}/dev/mailbox")
    assert mailbox.status_code == 200
    letter = next(item for item in mailbox.json() if item["to"] == email)
    token = letter["text"].split("token=")[1].split()[0]

    reset = await anon.post(
        f"{API}/auth/reset-password",
        json={"token": token, "new_password": "brand-new-password-9"},
    )
    assert reset.status_code == 204, reset.text

    # 重置密码后所有会话失效：账号可能已经外泄。
    assert (await client.get(f"{API}/auth/me")).status_code == 401

    login = await anon.post(
        f"{API}/auth/login", json={"email": email, "password": "brand-new-password-9"}
    )
    assert login.status_code == 200, login.text

    # 同一个 token 不能再用第二次
    replay = await anon.post(
        f"{API}/auth/reset-password",
        json={"token": token, "new_password": "yet-another-password-9"},
    )
    assert replay.status_code == 400
    assert replay.json()["code"] == "TOKEN_USED"


async def test_verify_email_consumes_token(anon: AsyncClient, cleanup: None) -> None:
    email = _email("verify")
    await _register(anon, email)

    mailbox = await anon.get(f"{API}/dev/mailbox")
    letter = next(item for item in mailbox.json() if item["to"] == email)
    token = letter["text"].split("token=")[1].split()[0]

    verified = await anon.post(f"{API}/auth/verify-email", json={"token": token})
    assert verified.status_code == 200, verified.text
    assert verified.json()["email_verified_at"] is not None

    me = await anon.get(f"{API}/auth/me")
    assert me.json()["user"]["email_verified_at"] is not None


# ---------------------------------------------------------------- 授权


def test_role_permission_matrix() -> None:
    assert has_permission("OWNER", Perm.WORKSPACE_DELETE)
    assert has_permission("ADMIN", Perm.CONTENT_APPROVE)
    assert not has_permission("ADMIN", Perm.WORKSPACE_DELETE)
    assert has_permission("EDITOR", Perm.CONTENT_WRITE)
    assert not has_permission("EDITOR", Perm.CONTENT_APPROVE)
    assert has_permission("VIEWER", Perm.CONTENT_READ)
    assert not has_permission("VIEWER", Perm.CONTENT_WRITE)
    assert not has_permission(None, Perm.CONTENT_READ)


async def test_me_reports_role_and_permissions(client: AsyncClient) -> None:
    response = await client.get(f"{API}/auth/me")
    assert response.status_code == 200
    body = response.json()
    assert body["user"]["email"] == "dev@xing.dev"
    for workspace in body["workspaces"]:
        assert workspace["role"] in {"OWNER", "ADMIN", "EDITOR", "VIEWER"}
        assert "workspace:read" in workspace["permissions"]


async def test_github_button_hidden_without_credentials(client: AsyncClient) -> None:
    response = await client.get(f"{API}/auth/providers")
    assert response.status_code == 200
    assert response.json()["github"] is False

    start = await client.get(f"{API}/auth/oauth/github/start", follow_redirects=False)
    assert start.status_code == 404
    assert start.json()["code"] == "OAUTH_DISABLED"


async def test_viewer_cannot_write(client: AsyncClient, cleanup: None) -> None:
    """角色在两层都被执行：同一租户内，VIEWER 能读、不能写。

    应用层 ``require()`` 先返回 403；RLS 的 ``*_write_guard`` 再兜底
    （即使新路由忘了挂 ``require()``，数据库也不会让 VIEWER 写穿）。
    """
    email = _email("viewer")
    body = (await _register(client, email)).json()
    workspace_id = body["workspaces"][0]["id"]

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(
            text(
                "update workspace_members set role = 'VIEWER' "
                "where workspace_id = :ws and user_id = :uid"
            ),
            {"ws": workspace_id, "uid": body["user"]["id"]},
        )
    await admin.dispose()

    # 读：仍然可以
    listed = await client.get(f"{API}/workspaces/{workspace_id}/contents")
    assert listed.status_code == 200

    # 写：403，且说明缺哪个权限
    denied = await client.post(
        f"{API}/workspaces/{workspace_id}/contents", json={"title": "VIEWER 不该写进来"}
    )
    assert denied.status_code == 403, denied.text
    assert denied.json()["code"] == "FORBIDDEN"
    assert denied.json()["details"]["permission"] == "content:write"

    # 审核同样不行（ADMIN 起步）
    approve = await client.post(f"{API}/workspaces/{workspace_id}/contents/{uuid4()}/approve")
    assert approve.status_code == 403


async def test_rls_blocks_viewer_write_beneath_the_app_layer(
    client: AsyncClient, cleanup: None
) -> None:
    """绕开应用层，直接在库里以 VIEWER 身份写 —— 必须被 policy 拒绝。

    应用层的 ``require()`` 与 RLS 是两道独立的墙。这条用例证明第二道是真的：
    即使某个新路由忘了加 ``require()``，数据也写不进去。

    用 ``xing_app``（NOBYPASSRLS）连接、只绑 GUC，不经过任何 service 代码，
    就是为了让「应用层」在这次写入中完全缺席。
    """
    email = _email("rlsviewer")
    body = (await _register(client, email)).json()
    workspace_id = body["workspaces"][0]["id"]
    user_id = body["user"]["id"]

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(
            text(
                "update workspace_members set role = 'VIEWER' "
                "where workspace_id = :ws and user_id = :uid"
            ),
            {"ws": workspace_id, "uid": user_id},
        )
    await admin.dispose()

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
                        "insert into contents (workspace_id, title, created_by) "
                        "values (:ws, 'VIEWER 不该写进来', :uid)"
                    ),
                    {"ws": workspace_id, "uid": user_id},
                )
    finally:
        await app_engine.dispose()


# ---------------------------------------------------------------- 邀请


async def test_invite_accept_grants_role_and_write_access(
    client: AsyncClient, anon: AsyncClient, cleanup: None
) -> None:
    """邀请闭环：发链接 → 另一个账号接受 → 成为成员 → 按角色可写。"""
    owner_email = _email("owner")
    body = (await _register(client, owner_email)).json()
    workspace_id = body["workspaces"][0]["id"]
    # 邀请成员要求邀请人邮箱已验证。
    await _verify_email(anon, owner_email)

    invitee_email = _email("invitee")
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/invites",
        json={"email": invitee_email, "role": "EDITOR"},
    )
    assert created.status_code == 201, created.text
    link = created.json()["link"]
    token = link.split("token=")[1]

    # 接受前：看不见这个工作区
    await _register(anon, invitee_email)
    assert (await anon.get(f"{API}/workspaces/{workspace_id}/contents")).status_code == 404

    accepted = await anon.post(f"{API}/invites/{token}/accept")
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["outcome"] == "JOINED"
    assert accepted.json()["role"] == "EDITOR"

    # 接受后：能读、能写（EDITOR 有 content:write）
    assert (await anon.get(f"{API}/workspaces/{workspace_id}/contents")).status_code == 200
    wrote = await anon.post(
        f"{API}/workspaces/{workspace_id}/contents", json={"title": "我加入后写的第一篇"}
    )
    assert wrote.status_code == 201, wrote.text

    # 同一张邀请不能再用第二次
    replay = await anon.post(f"{API}/invites/{token}/accept")
    assert replay.status_code == 409
    assert replay.json()["code"] == "INVITE_ACCEPTED"


async def test_invite_requires_matching_email(
    client: AsyncClient, anon: AsyncClient, cleanup: None
) -> None:
    """链接被转发到别的邮箱时不能加入 —— 否则邀请函等于随便送人。"""
    owner_email = _email("owner2")
    body = (await _register(client, owner_email)).json()
    workspace_id = body["workspaces"][0]["id"]
    await _verify_email(anon, owner_email)

    created = await client.post(
        f"{API}/workspaces/{workspace_id}/invites",
        json={"email": _email("intended"), "role": "VIEWER"},
    )
    token = created.json()["link"].split("token=")[1]

    await _register(anon, _email("stranger"))
    denied = await anon.post(f"{API}/invites/{token}/accept")
    assert denied.status_code == 403
    assert denied.json()["code"] == "INVITE_EMAIL_MISMATCH"


async def test_cannot_remove_last_owner(client: AsyncClient, cleanup: None) -> None:
    body = (await _register(client, _email("lastowner"))).json()
    workspace_id = body["workspaces"][0]["id"]
    owner_id = body["user"]["id"]

    response = await client.delete(f"{API}/workspaces/{workspace_id}/members/{owner_id}")
    assert response.status_code == 422
    assert response.json()["code"] == "CANNOT_REMOVE_SELF"
