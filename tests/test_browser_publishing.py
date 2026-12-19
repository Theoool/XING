"""Browser Worker 控制面：配对、任务租约、fencing 与跨租户隔离。"""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings

API = "/api/v1"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"pytest-browser-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    try:
        admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
        async with admin.begin() as conn:
            await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
        await admin.dispose()
    except Exception:
        pass


async def _create_content(client: AsyncClient, workspace_id: str) -> str:
    response = await client.post(
        f"{API}/workspaces/{workspace_id}/contents",
        json={
            "title": "Browser Worker 联调稿",
            "content_type": "ARTICLE",
            "body": "这是用于验证发布准备任务的正文。",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _pair_device(
    client: AsyncClient, workspace_id: str, name: str = "测试电脑"
) -> tuple[str, str]:
    code_response = await client.post(
        f"{API}/workspaces/{workspace_id}/browser-devices/pairing-codes",
        json={"device_name_hint": name},
    )
    assert code_response.status_code == 201, code_response.text
    pairing = code_response.json()
    pair_response = await client.post(
        f"{API}/browser-agent/pair",
        json={
            "code": pairing["code"],
            "device_name": name,
            "agent_version": "p1-test",
            "os": "win32",
            "capabilities": {"platforms": ["WECHAT"]},
        },
    )
    assert pair_response.status_code == 200, pair_response.text
    paired = pair_response.json()
    return paired["device_id"], paired["token"]


def _agent(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _create_account(
    client: AsyncClient, workspace_id: str, device_id: str, profile_key: str = "wechat-p0"
) -> str:
    response = await client.post(
        f"{API}/workspaces/{workspace_id}/platform-accounts",
        json={
            "device_id": device_id,
            "platform": "WECHAT",
            "profile_key": profile_key,
            "display_name": "测试公众号",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def test_pairing_claim_fencing_and_prepared_state(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    content_id = await _create_content(client, workspace_id)

    pairing_response = await client.post(
        f"{API}/workspaces/{workspace_id}/browser-devices/pairing-codes",
        json={"device_name_hint": "办公室电脑"},
    )
    assert pairing_response.status_code == 201, pairing_response.text
    pairing = pairing_response.json()
    pair_payload = {
        "code": pairing["code"],
        "device_name": "办公室电脑",
        "agent_version": "p1-test",
        "os": "win32",
        "capabilities": {"platforms": ["WECHAT"]},
    }
    paired = await client.post(f"{API}/browser-agent/pair", json=pair_payload)
    assert paired.status_code == 200, paired.text
    token = paired.json()["token"]
    device_id = paired.json()["device_id"]

    reused = await client.post(f"{API}/browser-agent/pair", json=pair_payload)
    assert reused.status_code == 401
    assert reused.json()["code"] == "PAIRING_CODE_INVALID"

    devices = await client.get(f"{API}/workspaces/{workspace_id}/browser-devices")
    assert devices.status_code == 200
    assert devices.json()[0]["status"] == "ACTIVE"
    assert devices.json()[0]["token_prefix"] == token[:10]

    account_id = await _create_account(client, workspace_id, device_id)
    create_job = await client.post(
        f"{API}/workspaces/{workspace_id}/contents/{content_id}/publish-jobs",
        json={"platform_account_id": account_id},
    )
    assert create_job.status_code == 201, create_job.text
    job = create_job.json()
    assert job["state"] == "DRAFT"
    assert job["payload"]["title"] == "Browser Worker 联调稿"

    duplicate = await client.post(
        f"{API}/workspaces/{workspace_id}/contents/{content_id}/publish-jobs",
        json={"platform_account_id": account_id},
    )
    assert duplicate.status_code == 200
    assert duplicate.json()["id"] == job["id"]

    needs_approval = await client.post(
        f"{API}/workspaces/{workspace_id}/publish-jobs/{job['id']}/enqueue"
    )
    assert needs_approval.status_code == 409
    assert needs_approval.json()["code"] == "PUBLISH_JOB_NEEDS_APPROVAL"

    approved = await client.post(
        f"{API}/workspaces/{workspace_id}/publish-jobs/{job['id']}/approve"
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["state"] == "APPROVED"

    enqueued = await client.post(
        f"{API}/workspaces/{workspace_id}/publish-jobs/{job['id']}/enqueue"
    )
    assert enqueued.status_code == 200, enqueued.text
    assert enqueued.json()["state"] == "QUEUED"

    second_job = await client.post(
        f"{API}/workspaces/{workspace_id}/contents/{content_id}/publish-jobs",
        json={
            "platform_account_id": account_id,
            "title": "第二条任务",
            "idempotency_key": f"second-{uuid4()}",
        },
    )
    assert second_job.status_code == 201
    blocked = await client.post(
        f"{API}/workspaces/{workspace_id}/publish-jobs/{second_job.json()['id']}/approve"
    )
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "PLATFORM_ACCOUNT_BUSY"

    claimed = await client.post(f"{API}/browser-agent/jobs/claim", headers=_agent(token))
    assert claimed.status_code == 200, claimed.text
    claim = claimed.json()
    assert claim["id"] == job["id"]
    assert claim["account"]["profile_key"] == "wechat-p0"
    assert claim["fencing_token"] == 1

    wrong_fence = await client.post(
        f"{API}/browser-agent/jobs/{job['id']}/heartbeat",
        headers=_agent(token),
        json={
            "lease_id": claim["lease_id"],
            "fencing_token": claim["fencing_token"] + 1,
            "phase": "FILLING",
        },
    )
    assert wrong_fence.status_code == 409
    assert wrong_fence.json()["code"] == "PUBLISH_LEASE_LOST"

    heartbeat = await client.post(
        f"{API}/browser-agent/jobs/{job['id']}/heartbeat",
        headers=_agent(token),
        json={
            "lease_id": claim["lease_id"],
            "fencing_token": claim["fencing_token"],
            "phase": "FILLING",
            "message": "正在填写公众号编辑器",
        },
    )
    assert heartbeat.status_code == 200, heartbeat.text

    complete = await client.post(
        f"{API}/browser-agent/jobs/{job['id']}/complete",
        headers=_agent(token),
        json={
            "lease_id": claim["lease_id"],
            "fencing_token": claim["fencing_token"],
            "outcome": "PREPARED",
            "adapter_version": claim["adapter_version"],
            "result": {"draft_saved": True, "draft_count_on_home": 1},
        },
    )
    assert complete.status_code == 200, complete.text
    assert complete.json()["state"] == "AWAITING_FINAL_CLICK"

    stale_complete = await client.post(
        f"{API}/browser-agent/jobs/{job['id']}/complete",
        headers=_agent(token),
        json={
            "lease_id": claim["lease_id"],
            "fencing_token": claim["fencing_token"],
            "outcome": "PREPARED",
            "adapter_version": claim["adapter_version"],
            "result": {},
        },
    )
    assert stale_complete.status_code == 409
    assert stale_complete.json()["code"] == "PUBLISH_LEASE_LOST"

    detail = await client.get(f"{API}/workspaces/{workspace_id}/publish-jobs/{job['id']}")
    assert detail.status_code == 200, detail.text
    full = detail.json()
    assert full["state"] == "AWAITING_FINAL_CLICK"
    assert len(full["attempts"]) == 1
    assert full["attempts"][0]["status"] == "SUCCEEDED"
    assert full["attempts"][0]["outcome"] == "PREPARED"
    assert full["attempts"][0]["phase"] == "DONE"
    assert full["attempts"][0]["message"] is None

    publications = await client.get(
        f"{API}/workspaces/{workspace_id}/contents/{content_id}/publications"
    )
    assert publications.status_code == 200
    assert publications.json() == []


async def test_device_token_is_scoped_to_its_workspace(client: AsyncClient, auth_headers) -> None:
    first = await client.post(f"{API}/workspaces", json={"name": f"pytest-A-{uuid4()}"})
    second = await client.post(f"{API}/workspaces", json={"name": f"pytest-B-{uuid4()}"})
    assert first.status_code == second.status_code == 201
    ws_a, ws_b = first.json()["id"], second.json()["id"]

    content_a = await _create_content(client, ws_a)
    content_b = await _create_content(client, ws_b)
    device_a, token_a = await _pair_device(client, ws_a, "A 电脑")
    device_b, _token_b = await _pair_device(client, ws_b, "B 电脑")
    account_a = await _create_account(client, ws_a, device_a, "wechat-a")
    account_b = await _create_account(client, ws_b, device_b, "wechat-b")

    job_a = await client.post(
        f"{API}/workspaces/{ws_a}/contents/{content_a}/publish-jobs",
        json={"platform_account_id": account_a},
    )
    job_b = await client.post(
        f"{API}/workspaces/{ws_b}/contents/{content_b}/publish-jobs",
        json={"platform_account_id": account_b},
    )
    assert job_a.status_code == job_b.status_code == 201
    for ws_id, job_response in ((ws_a, job_a), (ws_b, job_b)):
        job_id = job_response.json()["id"]
        approved = await client.post(f"{API}/workspaces/{ws_id}/publish-jobs/{job_id}/approve")
        assert approved.status_code == 200
        queued = await client.post(f"{API}/workspaces/{ws_id}/publish-jobs/{job_id}/enqueue")
        assert queued.status_code == 200

    claim = await client.post(f"{API}/browser-agent/jobs/claim", headers=_agent(token_a))
    assert claim.status_code == 200, claim.text
    assert claim.json()["id"] == job_a.json()["id"]

    # A 的 token 已经领走 A 的任务，不应看到或领取 B 的队列。
    again = await client.post(f"{API}/browser-agent/jobs/claim", headers=_agent(token_a))
    assert again.status_code == 200
    assert again.json() is None

    # 撤销令牌后认证立即失败。
    revoke = await client.post(f"{API}/workspaces/{ws_a}/browser-devices/{device_a}/revoke")
    assert revoke.status_code == 200
    accounts_after_revoke = await client.get(f"{API}/workspaces/{ws_a}/platform-accounts")
    assert accounts_after_revoke.status_code == 200
    assert accounts_after_revoke.json()[0]["status"] == "DISABLED"
    denied = await client.post(f"{API}/browser-agent/jobs/claim", headers=_agent(token_a))
    assert denied.status_code == 401
    assert denied.json()["code"] == "BROWSER_AGENT_UNAUTHENTICATED"


async def test_expired_lease_moves_to_needs_review_instead_of_retrying(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    content_id = await _create_content(client, workspace_id)
    device_id, token = await _pair_device(client, workspace_id, "断电测试电脑")
    account_id = await _create_account(client, workspace_id, device_id, "wechat-power-cut")
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/contents/{content_id}/publish-jobs",
        json={"platform_account_id": account_id},
    )
    assert created.status_code == 201, created.text
    job_id = created.json()["id"]
    assert (
        await client.post(f"{API}/workspaces/{workspace_id}/publish-jobs/{job_id}/approve")
    ).status_code == 200
    assert (
        await client.post(f"{API}/workspaces/{workspace_id}/publish-jobs/{job_id}/enqueue")
    ).status_code == 200
    claimed = await client.post(f"{API}/browser-agent/jobs/claim", headers=_agent(token))
    assert claimed.status_code == 200 and claimed.json()["id"] == job_id

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(
            text(
                "update publish_attempts "
                "set lease_expires_at = now() - interval '1 minute' "
                "where job_id = :job_id"
            ),
            {"job_id": job_id},
        )
    await admin.dispose()

    claim_again = await client.post(f"{API}/browser-agent/jobs/claim", headers=_agent(token))
    assert claim_again.status_code == 200
    assert claim_again.json() is None

    detail = await client.get(f"{API}/workspaces/{workspace_id}/publish-jobs/{job_id}")
    assert detail.status_code == 200
    data = detail.json()
    assert data["state"] == "NEEDS_REVIEW"
    assert data["error_code"] == "LEASE_EXPIRED"
    assert data["attempts"][0]["status"] == "EXPIRED"


async def test_mark_published_schedules_sampling_and_upserts_metrics(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    content_id = await _create_content(client, workspace_id)
    device_id, token = await _pair_device(client, workspace_id, "采样测试电脑")
    account_id = await _create_account(client, workspace_id, device_id, "wechat-metrics")
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/contents/{content_id}/publish-jobs",
        json={"platform_account_id": account_id},
    )
    assert created.status_code == 201
    job_id = created.json()["id"]
    assert (
        await client.post(f"{API}/workspaces/{workspace_id}/publish-jobs/{job_id}/approve")
    ).status_code == 200
    assert (
        await client.post(f"{API}/workspaces/{workspace_id}/publish-jobs/{job_id}/enqueue")
    ).status_code == 200
    claim = (await client.post(f"{API}/browser-agent/jobs/claim", headers=_agent(token))).json()
    complete = await client.post(
        f"{API}/browser-agent/jobs/{job_id}/complete",
        headers=_agent(token),
        json={
            "lease_id": claim["lease_id"],
            "fencing_token": claim["fencing_token"],
            "outcome": "PREPARED",
            "adapter_version": claim["adapter_version"],
            "result": {"draft_saved": True},
            "mutation_started": True,
        },
    )
    assert complete.status_code == 200

    marked = await client.post(
        f"{API}/workspaces/{workspace_id}/publish-jobs/{job_id}/mark-published",
        json={"publish_url": "https://mp.weixin.qq.com/s/test-metric"},
    )
    assert marked.status_code == 200, marked.text
    marked_body = marked.json()
    assert marked_body["job"]["state"] == "PUBLISHED"
    assert set(marked_body["scheduled_collections"]) == {"1H", "24H", "72H", "7D"}

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(
            text(
                "update browser_collection_jobs "
                "set due_at = now() - interval '1 minute' "
                "where publication_id = :publication_id and age_bucket = '1H'"
            ),
            {"publication_id": marked_body["publication_id"]},
        )
    await admin.dispose()

    collection = await client.post(f"{API}/browser-agent/collections/claim", headers=_agent(token))
    assert collection.status_code == 200, collection.text
    claimed_collection = collection.json()
    assert claimed_collection["age_bucket"] == "1H"

    done = await client.post(
        f"{API}/browser-agent/collections/{claimed_collection['id']}/complete",
        headers=_agent(token),
        json={
            "lease_id": claimed_collection["lease_id"],
            "fencing_token": claimed_collection["fencing_token"],
            "outcome": "SUCCEEDED",
            "views": 120,
            "likes": 8,
            "comments": 2,
            "shares": 1,
            "raw_metrics": {"阅读人数": 120, "点赞人数": 8},
        },
    )
    assert done.status_code == 200, done.text
    assert done.json()["state"] == "SUCCEEDED"

    snapshots = await client.get(
        f"{API}/workspaces/{workspace_id}/publications/{marked_body['publication_id']}/metrics"
    )
    assert snapshots.status_code == 200
    rows = snapshots.json()
    assert len(rows) == 1
    assert rows[0]["age_bucket"] == "1H"
    assert rows[0]["views"] == 120


async def test_safe_retry_requires_no_mutation_and_respects_fencing(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    content_id = await _create_content(client, workspace_id)
    device_id, token = await _pair_device(client, workspace_id, "重试测试电脑")
    account_id = await _create_account(client, workspace_id, device_id, "wechat-retry")
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/contents/{content_id}/publish-jobs",
        json={"platform_account_id": account_id},
    )
    job_id = created.json()["id"]
    await client.post(f"{API}/workspaces/{workspace_id}/publish-jobs/{job_id}/approve")
    await client.post(f"{API}/workspaces/{workspace_id}/publish-jobs/{job_id}/enqueue")
    first = (await client.post(f"{API}/browser-agent/jobs/claim", headers=_agent(token))).json()
    failed = await client.post(
        f"{API}/browser-agent/jobs/{job_id}/complete",
        headers=_agent(token),
        json={
            "lease_id": first["lease_id"],
            "fencing_token": first["fencing_token"],
            "outcome": "FAILED",
            "adapter_version": first["adapter_version"],
            "error_code": "CDP_START_TIMEOUT",
            "error_message": "Chrome 启动超时",
            "failure_category": "DEVICE",
            "mutation_started": False,
        },
    )
    assert failed.status_code == 200
    detail = (await client.get(f"{API}/workspaces/{workspace_id}/publish-jobs/{job_id}")).json()
    assert detail["state"] == "FAILED"
    assert detail["failure_category"] == "DEVICE"
    assert detail["retryable"] is True

    retry = await client.post(f"{API}/workspaces/{workspace_id}/publish-jobs/{job_id}/enqueue")
    assert retry.status_code == 200, retry.text
    second = (await client.post(f"{API}/browser-agent/jobs/claim", headers=_agent(token))).json()
    assert second["fencing_token"] == 2
    needs_review = await client.post(
        f"{API}/browser-agent/jobs/{job_id}/complete",
        headers=_agent(token),
        json={
            "lease_id": second["lease_id"],
            "fencing_token": second["fencing_token"],
            "outcome": "FAILED",
            "adapter_version": second["adapter_version"],
            "error_code": "WECHAT_FILL_READBACK_FAILED",
            "error_message": "字段回读不一致",
            "failure_category": "CONTENT",
            "mutation_started": True,
        },
    )
    assert needs_review.status_code == 200
    final = (await client.get(f"{API}/workspaces/{workspace_id}/publish-jobs/{job_id}")).json()
    assert final["state"] == "FAILED"
    assert final["retryable"] is False
    blocked = await client.post(f"{API}/workspaces/{workspace_id}/publish-jobs/{job_id}/enqueue")
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "PUBLISH_JOB_RETRY_NOT_SAFE"


async def test_xiaohongshu_job_kind_and_zhihu_is_not_advertised(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    content_id = await _create_content(client, workspace_id)
    device_id, token = await _pair_device(client, workspace_id, "多平台测试电脑")

    zhihu = await client.post(
        f"{API}/workspaces/{workspace_id}/platform-accounts",
        json={
            "device_id": device_id,
            "platform": "ZHIHU",
            "profile_key": "zhihu-main",
            "display_name": "暂不适配",
        },
    )
    assert zhihu.status_code == 422

    xhs = await client.post(
        f"{API}/workspaces/{workspace_id}/platform-accounts",
        json={
            "device_id": device_id,
            "platform": "XIAOHONGSHU",
            "profile_key": "xhs-main",
            "display_name": "测试小红书",
        },
    )
    assert xhs.status_code == 201, xhs.text
    job = await client.post(
        f"{API}/workspaces/{workspace_id}/contents/{content_id}/publish-jobs",
        json={"platform_account_id": xhs.json()["id"], "title": "小红书短标题", "body": "短正文"},
    )
    assert job.status_code == 201, job.text
    assert job.json()["job_kind"] == "XIAOHONGSHU_DRAFT"
    await client.post(f"{API}/workspaces/{workspace_id}/publish-jobs/{job.json()['id']}/approve")
    await client.post(f"{API}/workspaces/{workspace_id}/publish-jobs/{job.json()['id']}/enqueue")
    claimed = await client.post(f"{API}/browser-agent/jobs/claim", headers=_agent(token))
    assert claimed.status_code == 200
    assert claimed.json()["adapter_version"] == "p2.0.0"

    too_long = await client.post(
        f"{API}/workspaces/{workspace_id}/contents/{content_id}/publish-jobs",
        json={
            "platform_account_id": xhs.json()["id"],
            "title": "这是一个明显超过小红书二十字标题限制的测试标题",
            "body": "短正文",
        },
    )
    assert too_long.status_code == 422
    assert too_long.json()["code"] == "PUBLISH_TITLE_TOO_LONG"


async def test_manual_review_recheck_requeues_explicitly(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    content_id = await _create_content(client, workspace_id)
    device_id, token = await _pair_device(client, workspace_id, "人工复核电脑")
    account_id = await _create_account(client, workspace_id, device_id, "wechat-review")
    job = (
        await client.post(
            f"{API}/workspaces/{workspace_id}/contents/{content_id}/publish-jobs",
            json={"platform_account_id": account_id},
        )
    ).json()
    await client.post(f"{API}/workspaces/{workspace_id}/publish-jobs/{job['id']}/approve")
    await client.post(f"{API}/workspaces/{workspace_id}/publish-jobs/{job['id']}/enqueue")
    claim = (await client.post(f"{API}/browser-agent/jobs/claim", headers=_agent(token))).json()
    completed = await client.post(
        f"{API}/browser-agent/jobs/{job['id']}/complete",
        headers=_agent(token),
        json={
            "lease_id": claim["lease_id"],
            "fencing_token": claim["fencing_token"],
            "outcome": "NEEDS_REVIEW",
            "adapter_version": claim["adapter_version"],
            "error_code": "WECHAT_FILL_READBACK_FAILED",
            "failure_category": "CONTENT",
            "mutation_started": True,
        },
    )
    assert completed.status_code == 200
    reviewed = await client.post(
        f"{API}/workspaces/{workspace_id}/publish-jobs/{job['id']}/requeue-review"
    )
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["state"] == "QUEUED"


async def test_cancelled_job_does_not_block_recreating_same_content(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    content_id = await _create_content(client, workspace_id)
    device_id, _token = await _pair_device(client, workspace_id, "取消重建电脑")
    account_id = await _create_account(client, workspace_id, device_id, "wechat-recreate")
    first = await client.post(
        f"{API}/workspaces/{workspace_id}/contents/{content_id}/publish-jobs",
        json={"platform_account_id": account_id},
    )
    assert first.status_code == 201
    cancelled = await client.post(
        f"{API}/workspaces/{workspace_id}/publish-jobs/{first.json()['id']}/cancel"
    )
    assert cancelled.status_code == 200
    second = await client.post(
        f"{API}/workspaces/{workspace_id}/contents/{content_id}/publish-jobs",
        json={"platform_account_id": account_id},
    )
    assert second.status_code == 201, second.text
    assert second.json()["id"] != first.json()["id"]
    assert second.json()["state"] == "DRAFT"


async def test_duplicate_profile_binding_returns_actionable_conflict(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    device_id, _token = await _pair_device(client, workspace_id, "重复绑定电脑")
    first = await _create_account(client, workspace_id, device_id, "wechat-duplicate")
    assert first
    second = await client.post(
        f"{API}/workspaces/{workspace_id}/platform-accounts",
        json={
            "device_id": device_id,
            "platform": "WECHAT",
            "profile_key": "wechat-duplicate",
            "display_name": "重复账号",
        },
    )
    assert second.status_code == 409
    assert second.json()["code"] == "PLATFORM_ACCOUNT_ALREADY_BOUND"
    assert "已经绑定" in second.json()["detail"]


async def test_re_pairing_same_installation_reuses_device_and_accounts(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    installation_id = "install-test-12345678"
    first_code = (
        await client.post(
            f"{API}/workspaces/{workspace_id}/browser-devices/pairing-codes",
            json={"device_name_hint": "同一台电脑", "installation_id": installation_id},
        )
    ).json()
    first_pair = await client.post(
        f"{API}/browser-agent/pair",
        json={
            "code": first_code["code"],
            "installation_id": installation_id,
            "device_name": "同一台电脑",
            "agent_version": "test",
            "os": "win32",
            "capabilities": {},
        },
    )
    assert first_pair.status_code == 200, first_pair.text
    device_id = first_pair.json()["device_id"]
    first_token = first_pair.json()["token"]
    await _create_account(client, workspace_id, device_id, "wechat-reuse")

    second_code = await client.post(
        f"{API}/workspaces/{workspace_id}/browser-devices/pairing-codes",
        json={"device_name_hint": "同一台电脑", "installation_id": installation_id},
    )
    assert second_code.status_code == 201, second_code.text
    assert second_code.json()["device_id"] == device_id
    old_token = await client.post(
        f"{API}/browser-agent/heartbeat",
        headers=_agent(first_token),
        json={"agent_version": "test", "os": "win32", "capabilities": {}},
    )
    assert old_token.status_code == 401

    second_pair = await client.post(
        f"{API}/browser-agent/pair",
        json={
            "code": second_code.json()["code"],
            "installation_id": installation_id,
            "device_name": "同一台电脑",
            "agent_version": "test",
            "os": "win32",
            "capabilities": {},
        },
    )
    assert second_pair.status_code == 200, second_pair.text
    assert second_pair.json()["device_id"] == device_id
    new_token = second_pair.json()["token"]
    heartbeat = await client.post(
        f"{API}/browser-agent/heartbeat",
        headers=_agent(new_token),
        json={"agent_version": "test", "os": "win32", "capabilities": {}},
    )
    assert heartbeat.status_code == 200
    accounts = await client.get(f"{API}/workspaces/{workspace_id}/platform-accounts")
    assert len(accounts.json()) == 1
    assert accounts.json()[0]["device_id"] == device_id


async def test_publish_job_update_and_delete_crud(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    content_id = await _create_content(client, workspace_id)
    device_id, _token = await _pair_device(client, workspace_id, "任务 CRUD 电脑")
    account_id = await _create_account(client, workspace_id, device_id, "wechat-crud")
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/contents/{content_id}/publish-jobs",
        json={"platform_account_id": account_id},
    )
    assert created.status_code == 201
    job_id = created.json()["id"]

    updated = await client.patch(
        f"{API}/workspaces/{workspace_id}/publish-jobs/{job_id}",
        json={"title": "修改后的标题", "body": "修改后的正文", "max_attempts": 5},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["payload"] == {"title": "修改后的标题", "body": "修改后的正文"}
    assert updated.json()["max_attempts"] == 5

    deleted_draft = await client.delete(f"{API}/workspaces/{workspace_id}/publish-jobs/{job_id}")
    assert deleted_draft.status_code == 204
    missing = await client.get(f"{API}/workspaces/{workspace_id}/publish-jobs/{job_id}")
    assert missing.status_code == 404

    active = await client.post(
        f"{API}/workspaces/{workspace_id}/contents/{content_id}/publish-jobs",
        json={
            "platform_account_id": account_id,
            "title": "运行中任务",
            "idempotency_key": "active-crud",
        },
    )
    active_id = active.json()["id"]
    assert (
        await client.post(f"{API}/workspaces/{workspace_id}/publish-jobs/{active_id}/approve")
    ).status_code == 200
    assert (
        await client.post(f"{API}/workspaces/{workspace_id}/publish-jobs/{active_id}/enqueue")
    ).status_code == 200
    blocked = await client.delete(f"{API}/workspaces/{workspace_id}/publish-jobs/{active_id}")
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "PUBLISH_JOB_NOT_DELETABLE"


async def test_collection_job_crud(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    content_id = await _create_content(client, workspace_id)
    device_id, _token = await _pair_device(client, workspace_id, "采样 CRUD 电脑")
    account_id = await _create_account(client, workspace_id, device_id, "wechat-sampling-crud")
    publication = await client.post(
        f"{API}/workspaces/{workspace_id}/contents/{content_id}/publish",
        json={"platform": "WECHAT", "publish_url": "https://mp.weixin.qq.com/s/crud-probe"},
    )
    assert publication.status_code == 201
    publication_id = publication.json()["id"]

    created = await client.post(
        f"{API}/workspaces/{workspace_id}/collection-jobs",
        json={
            "publication_id": publication_id,
            "platform_account_id": account_id,
            "age_bucket": "6H",
        },
    )
    assert created.status_code == 201, created.text
    collection_id = created.json()["id"]

    listed = await client.get(
        f"{API}/workspaces/{workspace_id}/collection-jobs",
        params={"publication_id": publication_id},
    )
    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()] == [collection_id]
    detail = await client.get(f"{API}/workspaces/{workspace_id}/collection-jobs/{collection_id}")
    assert detail.status_code == 200

    cancelled = await client.patch(
        f"{API}/workspaces/{workspace_id}/collection-jobs/{collection_id}",
        json={"state": "CANCELLED"},
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["state"] == "CANCELLED"
    rescheduled = await client.patch(
        f"{API}/workspaces/{workspace_id}/collection-jobs/{collection_id}",
        json={"state": "SCHEDULED"},
    )
    assert rescheduled.status_code == 200
    assert rescheduled.json()["state"] == "SCHEDULED"

    deleted = await client.delete(
        f"{API}/workspaces/{workspace_id}/collection-jobs/{collection_id}"
    )
    assert deleted.status_code == 204
    gone = await client.get(f"{API}/workspaces/{workspace_id}/collection-jobs/{collection_id}")
    assert gone.status_code == 404

async def test_publish_job_rich_html_snapshot_roundtrip(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    content_id = await _create_content(client, workspace_id)
    device_id, _token = await _pair_device(client, workspace_id, "排版快照电脑")
    account_id = await _create_account(client, workspace_id, device_id, "wechat-rich-html")
    rich_html = (
        '<section style="font-size:16px;line-height:1.8">'
        '<h2 style="color:#b33f26">小标题</h2>'
        "<p><strong>加粗</strong>与<em>斜体</em></p>"
        "</section>"
    )
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/contents/{content_id}/publish-jobs",
        json={
            "platform_account_id": account_id,
            "title": "保留排版的发布任务",
            "body": "## 小标题\n\n**加粗**与*斜体*",
            "html": rich_html,
        },
    )
    assert created.status_code == 201, created.text
    job = created.json()
    assert job["payload"]["html"] == rich_html
    job_id = job["id"]

    listed = await client.get(
        f"{API}/workspaces/{workspace_id}/publish-jobs", params={"content_id": content_id}
    )
    assert listed.status_code == 200, listed.text
    assert "html" not in listed.json()[0]["payload"]
    detail = await client.get(f"{API}/workspaces/{workspace_id}/publish-jobs/{job_id}")
    assert detail.status_code == 200, detail.text
    assert "html" not in detail.json()["payload"]

    # 仅调整执行参数时，排版快照应原样保留。
    kept = await client.patch(
        f"{API}/workspaces/{workspace_id}/publish-jobs/{job_id}",
        json={"max_attempts": 4},
    )
    assert kept.status_code == 200, kept.text
    assert kept.json()["payload"]["html"] == rich_html

    # 不安全的排版标签被拒绝。
    unsafe = await client.patch(
        f"{API}/workspaces/{workspace_id}/publish-jobs/{job_id}",
        json={"html": "<section><script>alert(1)</script></section>"},
    )
    assert unsafe.status_code == 422
    assert unsafe.json()["code"] == "PUBLISH_HTML_UNSAFE"

    # 修改正文却未提供新排版时，不能让旧排版继续冒充新内容。
    dropped = await client.patch(
        f"{API}/workspaces/{workspace_id}/publish-jobs/{job_id}",
        json={"title": "改了标题"},
    )
    assert dropped.status_code == 200, dropped.text
    assert "html" not in dropped.json()["payload"]

    replacement = '<section style="font-size:16px"><p><em>新排版</em></p></section>'
    updated = await client.patch(
        f"{API}/workspaces/{workspace_id}/publish-jobs/{job_id}",
        json={"body": "*新排版*", "html": replacement},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["payload"]["html"] == replacement
