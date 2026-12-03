"""W6 托付能力：单篇/整库导出、回收站、30 天清理。"""

from __future__ import annotations

import io
import json
import zipfile
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import WorkerSession
from xing.models.asset import AssetEvent
from xing.models.content import Content, ContentVersion
from xing.services import query_record_service, trash_service

API = "/api/v1"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"export-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


async def _create_asset(
    client: AsyncClient,
    workspace_id: str,
    *,
    title: str = "导出测试资产",
    body: str = "这是正文第一段。\n\n这是正文第二段。",
    parent_asset_id: str | None = None,
) -> dict:
    response = await client.post(
        f"{API}/workspaces/{workspace_id}/assets",
        json={
            "title": title,
            "body": body,
            "asset_type": "NOTE",
            "asset_kind": "SOURCE",
            "summary": "用于导出测试",
            "source_type": "PASTE",
            "parent_asset_id": parent_asset_id,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _add_tag(client: AsyncClient, workspace_id: str, name: str) -> str:
    response = await client.post(
        f"{API}/workspaces/{workspace_id}/taxonomy/tags",
        json={"dimension": "TOPIC", "name": name},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def test_single_export_has_front_matter_tags_and_relation(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    parent = await _create_asset(client, workspace_id, title="母资产")
    child = await _create_asset(
        client, workspace_id, title="派生资产", parent_asset_id=parent["id"]
    )
    tag_id = await _add_tag(client, workspace_id, "AI 工具")
    tagged = await client.put(
        f"{API}/workspaces/{workspace_id}/assets/{child['id']}/tags",
        json={"tag_ids": [tag_id]},
    )
    assert tagged.status_code == 200, tagged.text

    exported = await client.get(
        f"{API}/workspaces/{workspace_id}/assets/{child['id']}/export"
    )
    assert exported.status_code == 200, exported.text
    assert exported.headers["content-type"].startswith("text/markdown")
    assert "attachment" in exported.headers["content-disposition"]
    markdown = exported.text
    assert markdown.startswith("---\n")
    assert f'id: {child["id"]}' in markdown
    assert "title: 派生资产" in markdown
    assert "- dimension: TOPIC" in markdown
    assert "name: AI 工具" in markdown
    assert f"derived_from: {parent['id']}" in markdown
    assert "这是正文第一段。" in markdown

    async with WorkerSession() as session:
        events = (
            await session.scalars(
                select(AssetEvent).where(
                    AssetEvent.content_id == UUID(child["id"]),
                    AssetEvent.event_type == "EXPORTED",
                )
            )
        ).all()
        assert len(events) == 1
        assert events[0].payload["format"] == "markdown"


async def test_workspace_zip_contains_manifest_relations_and_assets(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    parent = await _create_asset(client, workspace_id, title="母资产")
    child = await _create_asset(
        client, workspace_id, title="派生资产", parent_asset_id=parent["id"]
    )
    third = await _create_asset(client, workspace_id, title="第三篇")

    exported = await client.get(f"{API}/workspaces/{workspace_id}/assets/export")
    assert exported.status_code == 200, exported.text
    assert exported.headers["content-type"].startswith("application/zip")

    with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
        names = set(archive.namelist())
        assert "manifest.json" in names
        assert "relations.json" in names
        assert "README.md" in names
        md_files = sorted(name for name in names if name.startswith("assets/"))
        assert len(md_files) == 3

        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["format"] == "xing.export.v1"
        assert manifest["asset_count"] == 3
        assert {row["id"] for row in manifest["assets"]} == {
            parent["id"],
            child["id"],
            third["id"],
        }

        relations = json.loads(archive.read("relations.json"))
        assert relations["format"] == "xing.relations.v1"
        assert {
            "from": child["id"],
            "type": "DERIVED_FROM",
            "to": parent["id"],
        } in relations["relations"]

        joined = "\n".join(archive.read(name).decode("utf-8") for name in md_files)
        assert "母资产" in joined
        assert "派生资产" in joined


async def test_trash_restore_and_purge_keeps_or_removes_versions(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    asset = await _create_asset(client, workspace_id, title="要删除的资产")
    tag_id = await _add_tag(client, workspace_id, "待删")
    await client.put(
        f"{API}/workspaces/{workspace_id}/assets/{asset['id']}/tags",
        json={"tag_ids": [tag_id]},
    )
    versioned = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/{asset['id']}/versions",
        json={"body": "第二版正文"},
    )
    assert versioned.status_code == 201, versioned.text
    ready = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/{asset['id']}/ready",
        json={"note": "删除前已署名"},
    )
    assert ready.status_code == 200, ready.text
    assert ready.json()["status"] == "READY"

    no_confirm = await client.delete(
        f"{API}/workspaces/{workspace_id}/assets/{asset['id']}"
    )
    assert no_confirm.status_code == 400, no_confirm.text
    assert no_confirm.json()["code"] == "CONFIRM_REQUIRED"

    trashed = await client.delete(
        f"{API}/workspaces/{workspace_id}/assets/{asset['id']}",
        params={"confirm": "true"},
    )
    assert trashed.status_code == 200, trashed.text
    assert trashed.json()["deleted_at"] is not None
    assert trashed.json()["days_left"] == 30

    listed = await client.get(f"{API}/workspaces/{workspace_id}/assets")
    assert listed.status_code == 200
    assert listed.json() == []

    gone = await client.get(
        f"{API}/workspaces/{workspace_id}/assets/{asset['id']}"
    )
    assert gone.status_code == 404, gone.text

    trash = await client.get(f"{API}/workspaces/{workspace_id}/assets/trash")
    assert trash.status_code == 200, trash.text
    assert [row["id"] for row in trash.json()] == [asset["id"]]

    # 删除必须让查询快照失效，否则未来的 L1 短路会复用已删资产的结果。
    async with WorkerSession() as session:
        snapshot = await query_record_service.capture_snapshot(
            session, workspace_id=UUID(workspace_id), scope={"type": "WORKSPACE"}
        )
        assert snapshot["deleted_count"] == 1

    restored = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/{asset['id']}/trash/restore"
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["id"] == asset["id"]
    assert restored.json()["status"] == "READY"
    assert restored.json()["ready_by"] is not None

    versions = await client.get(
        f"{API}/workspaces/{workspace_id}/assets/{asset['id']}/versions"
    )
    assert versions.status_code == 200, versions.text
    assert len(versions.json()) == 2

    tags = await client.get(
        f"{API}/workspaces/{workspace_id}/assets/{asset['id']}/tags"
    )
    assert tags.status_code == 200, tags.text
    assert [row["name"] for row in tags.json()] == ["待删"]

    # 再删一次，手动把 deleted_at 拨到 31 天前，验证物理清理连同版本一起删。
    await client.delete(
        f"{API}/workspaces/{workspace_id}/assets/{asset['id']}",
        params={"confirm": "true"},
    )
    async with WorkerSession() as session:
        row = await session.get(Content, UUID(asset["id"]))
        assert row is not None
        row.deleted_at = datetime.now(UTC) - timedelta(days=31)
        await session.commit()
        purged = await trash_service.purge_expired(session)
        assert purged == 1
        assert await session.get(Content, UUID(asset["id"])) is None
        left = (
            await session.scalars(
                select(ContentVersion).where(ContentVersion.content_id == UUID(asset["id"]))
            )
        ).all()
        assert left == []

async def test_workspace_zip_can_export_50_assets(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    for index in range(50):
        await _create_asset(
            client,
            workspace_id,
            title=f"批量导出 {index:02d}",
            body=f"第 {index} 篇正文。",
        )

    exported = await client.get(f"{API}/workspaces/{workspace_id}/assets/export")
    assert exported.status_code == 200, exported.text
    with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["asset_count"] == 50
        assert len([name for name in archive.namelist() if name.startswith("assets/")]) == 50
