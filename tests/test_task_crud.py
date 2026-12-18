"""通用历史任务 CRUD。"""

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
    response = await client.post(f"{API}/workspaces", json={"name": f"pytest-task-crud-{uuid4()}"})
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


async def test_task_update_and_delete_terminal_history(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/tasks",
        json={"task_type": "crud_probe", "input": {"value": 1}},
    )
    assert created.status_code == 201, created.text
    task_id = created.json()["id"]

    updated = await client.patch(
        f"{API}/workspaces/{workspace_id}/tasks/{task_id}",
        json={"priority": 9, "input": {"value": 2}, "max_retries": 4},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["priority"] == 9
    assert updated.json()["input"] == {"value": 2}
    assert updated.json()["max_retries"] == 4

    blocked = await client.delete(f"{API}/workspaces/{workspace_id}/tasks/{task_id}")
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "TASK_NOT_DELETABLE"

    cancelled = await client.post(
        f"{API}/workspaces/{workspace_id}/tasks/{task_id}/cancel",
        params={"reason": "crud cleanup"},
    )
    assert cancelled.status_code == 200
    not_editable = await client.patch(
        f"{API}/workspaces/{workspace_id}/tasks/{task_id}", json={"priority": 1}
    )
    assert not_editable.status_code == 409
    assert not_editable.json()["code"] == "TASK_NOT_EDITABLE"

    deleted = await client.delete(f"{API}/workspaces/{workspace_id}/tasks/{task_id}")
    assert deleted.status_code == 204
    missing = await client.get(f"{API}/workspaces/{workspace_id}/tasks/{task_id}")
    assert missing.status_code == 404
