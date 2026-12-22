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
from xing.db.worker import privileged_worker_session
from xing.models.asset import AssetEvent
from xing.models.content import Content, ContentVersion
from xing.models.production import Production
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

    async with privileged_worker_session() as session:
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
        assert manifest["format"] == "xing.export.v2"
        assert manifest["asset_count"] == 3
        assert {row["id"] for row in manifest["assets"]} == {
            parent["id"],
            child["id"],
            third["id"],
        }

        relations = json.loads(archive.read("relations.json"))
        assert relations["format"] == "xing.relations.v2"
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
    async with privileged_worker_session() as session:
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
    async with privileged_worker_session() as session:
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


async def test_purge_requires_trash_first_and_removes_versions(
    client: AsyncClient, workspace: dict
) -> None:
    """彻底删除是两步：先移入回收站，再物理删除。

    这条用例守的是「不能一步删掉在线资产」——直接物理删除没有后悔窗口，
    而误触一次就不可逆。
    """
    workspace_id = workspace["id"]
    asset = await _create_asset(client, workspace_id, title="待彻底删除")
    await client.post(
        f"{API}/workspaces/{workspace_id}/assets/{asset['id']}/versions",
        json={"body": "第二版正文"},
    )

    no_confirm = await client.delete(
        f"{API}/workspaces/{workspace_id}/assets/{asset['id']}/purge"
    )
    assert no_confirm.status_code == 400, no_confirm.text
    assert no_confirm.json()["code"] == "CONFIRM_REQUIRED"

    online = await client.delete(
        f"{API}/workspaces/{workspace_id}/assets/{asset['id']}/purge",
        params={"confirm": "true"},
    )
    assert online.status_code == 409, online.text
    assert online.json()["code"] == "ASSET_NOT_TRASHED"

    await client.delete(
        f"{API}/workspaces/{workspace_id}/assets/{asset['id']}",
        params={"confirm": "true"},
    )
    purged = await client.delete(
        f"{API}/workspaces/{workspace_id}/assets/{asset['id']}/purge",
        params={"confirm": "true"},
    )
    assert purged.status_code == 204, purged.text

    async with privileged_worker_session() as session:
        assert await session.get(Content, UUID(asset["id"])) is None
        left = (
            await session.scalars(
                select(ContentVersion).where(ContentVersion.content_id == UUID(asset["id"]))
            )
        ).all()
        assert left == []

    trash = await client.get(f"{API}/workspaces/{workspace_id}/assets/trash")
    assert trash.json() == []


async def test_empty_trash_only_touches_current_workspace(
    client: AsyncClient, workspace: dict
) -> None:
    """清空回收站必须限定工作区。

    漏掉 workspace_id 的一个空指针就会清掉整库，这是最难在事后补救的一类
    错误，所以用两个工作区对撞来证明边界。
    """
    first_id = workspace["id"]
    second = await client.post(f"{API}/workspaces", json={"name": f"empty-{uuid4()}"})
    assert second.status_code == 201, second.text
    second_id = second.json()["id"]

    kept = await _create_asset(client, first_id, title="别的库里的资产")
    rows = (
        (first_id, "要清掉一"),
        (first_id, "要清掉二"),
        (second_id, "保留"),
    )
    for workspace_key, title in rows:
        created = await _create_asset(client, workspace_key, title=title)
        await client.delete(
            f"{API}/workspaces/{workspace_key}/assets/{created['id']}",
            params={"confirm": "true"},
        )

    no_confirm = await client.post(f"{API}/workspaces/{first_id}/assets/trash/empty")
    assert no_confirm.status_code == 400, no_confirm.text

    emptied = await client.post(
        f"{API}/workspaces/{first_id}/assets/trash/empty", params={"confirm": "true"}
    )
    assert emptied.status_code == 200, emptied.text
    assert emptied.json()["purged"] == 2

    assert (await client.get(f"{API}/workspaces/{first_id}/assets/trash")).json() == []
    other = await client.get(f"{API}/workspaces/{second_id}/assets/trash")
    assert len(other.json()) == 1
    assert (await client.get(f"{API}/workspaces/{first_id}/assets/{kept['id']}")).status_code == 200

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": second_id})
    await admin.dispose()


async def test_empty_trash_skips_assets_referenced_by_productions(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    in_use = await _create_asset(client, workspace_id, title="有下游产物")
    free = await _create_asset(client, workspace_id, title="可以清掉")
    for asset in (in_use, free):
        trashed = await client.delete(
            f"{API}/workspaces/{workspace_id}/assets/{asset['id']}",
            params={"confirm": "true"},
        )
        assert trashed.status_code == 200, trashed.text

    async with privileged_worker_session() as session:
        session.add(
            Production(
                workspace_id=UUID(workspace_id),
                content_id=UUID(in_use["id"]),
                content_version_number=1,
            )
        )
        await session.commit()

    emptied = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/trash/empty", params={"confirm": "true"}
    )
    assert emptied.status_code == 200, emptied.text
    payload = emptied.json()
    assert payload == {"purged": 1, "skipped": 1, "in_use_ids": [in_use["id"]]}

    remaining = await client.get(f"{API}/workspaces/{workspace_id}/assets/trash")
    assert [row["id"] for row in remaining.json()] == [in_use["id"]]


async def test_purge_expired_respects_workspace_and_skips_in_use(
    client: AsyncClient, workspace: dict
) -> None:
    first_id = workspace["id"]
    second = await client.post(f"{API}/workspaces", json={"name": f"purge-{uuid4()}"})
    assert second.status_code == 201, second.text
    second_id = second.json()["id"]

    in_use = await _create_asset(client, first_id, title="被引用的过期项")
    expired = await _create_asset(client, first_id, title="可清理的过期项")
    other_expired = await _create_asset(client, second_id, title="别的工作区的过期项")
    for workspace_key, asset in (
        (first_id, in_use),
        (first_id, expired),
        (second_id, other_expired),
    ):
        await client.delete(
            f"{API}/workspaces/{workspace_key}/assets/{asset['id']}",
            params={"confirm": "true"},
        )

    old = datetime.now(UTC) - timedelta(days=31)
    async with privileged_worker_session() as session:
        for asset in (in_use, expired, other_expired):
            row = await session.get(Content, UUID(asset["id"]))
            assert row is not None
            row.deleted_at = old
        session.add(
            Production(
                workspace_id=UUID(first_id),
                content_id=UUID(in_use["id"]),
                content_version_number=1,
            )
        )
        await session.commit()

        # 只清当前工作区：别的工作区的过期项即便在本事务里可见也不能碰。
        assert await trash_service.purge_expired(session, workspace_id=UUID(first_id)) == 1
        assert await session.get(Content, UUID(in_use["id"])) is not None
        assert await session.get(Content, UUID(expired["id"])) is None
        assert await session.get(Content, UUID(other_expired["id"])) is not None

        assert await trash_service.purge_expired(session, workspace_id=UUID(second_id)) == 1
        assert await session.get(Content, UUID(other_expired["id"])) is None

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": second_id})
    await admin.dispose()


async def test_wechat_html_export_has_inline_styles(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    asset = await _create_asset(
        client,
        workspace_id,
        title="公众号排版测试",
        body=(
            "## 先说结论\n\n"
            "这是**加粗**和[链接](https://example.com)的一段。\n\n"
            "- 第一条\n- 第二条\n\n"
            "> 这是一段引用。\n\n"
            "### 一个小标题\n\n"
            "最后一段。"
        ),
    )

    exported = await client.get(
        f"{API}/workspaces/{workspace_id}/assets/{asset['id']}/export/wechat"
    )
    assert exported.status_code == 200, exported.text
    assert exported.headers["content-type"].startswith("text/html")
    body = exported.text
    assert 'data-xing-export="wechat-html"' in body
    assert "<h1" in body and "公众号排版测试" in body
    assert "<h2" in body and "先说结论" in body
    assert "<strong" in body and "加粗" in body
    assert "https://example.com" in body
    assert "<ul" in body and "<li" in body
    assert "<blockquote" in body
    assert "font-size:16px" in body

async def test_wechat_html_export_supports_market_templates(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    asset = await _create_asset(
        client,
        workspace_id,
        title="模板测试",
        body="## 第一章节\n\n正文。\n\n## 第二章节\n\n正文。",
    )

    templates = await client.get(f"{API}/workspaces/{workspace_id}/wechat/templates")
    assert templates.status_code == 200, templates.text
    catalog = templates.json()
    assert len(catalog) >= 6
    ids = {row["id"] for row in catalog}
    assert {"paper", "minimal", "business", "tech", "warm", "festival", "notes"} <= ids
    assert all(row["accent"].startswith("#") and row["paper"].startswith("#") for row in catalog)

    exported = await client.get(
        f"{API}/workspaces/{workspace_id}/assets/{asset['id']}/export/wechat",
        params={"template": "business"},
    )
    assert exported.status_code == 200, exported.text
    body = exported.text
    assert 'data-template="business"' in body
    assert "background:#eef4fb" in body
    assert ">01</span>" in body and ">02</span>" in body

    unknown = await client.get(
        f"{API}/workspaces/{workspace_id}/assets/{asset['id']}/export/wechat",
        params={"template": "does-not-exist"},
    )
    assert unknown.status_code == 400, unknown.text
    assert unknown.json()["code"] == "UNKNOWN_WECHAT_TEMPLATE"

