"""资产 API 的第一条纵切：创建、列表、版本、READY、归档、租户隔离。"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import privileged_worker_session
from xing.models.task import Task

API = "/api/v1"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"asset-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()

    yield created

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


async def test_asset_lifecycle(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]

    created = await client.post(
        f"{API}/workspaces/{workspace_id}/assets",
        json={
            "title": "我为什么不再追 AI 热点",
            "body": "这是一篇测试正文。",
            "asset_type": "NOTE",
            "asset_kind": "SOURCE",
            "summary": "关于选题纪律的一条笔记",
            "source_type": "PASTE",
            "visibility": "WORKSPACE",
            "language": "zh",
        },
    )
    assert created.status_code == 201, created.text
    asset = created.json()
    asset_id = asset["id"]
    assert asset["asset_type"] == "NOTE"
    assert asset["asset_kind"] == "SOURCE"
    assert asset["status"] == "DRAFT"
    assert asset["current_version"]["body"] == "这是一篇测试正文。"

    listed = await client.get(
        f"{API}/workspaces/{workspace_id}/assets",
        params={"asset_type": "NOTE", "q": "选题"},
    )
    assert listed.status_code == 200, listed.text
    assert [row["id"] for row in listed.json()] == [asset_id]

    patched = await client.patch(
        f"{API}/workspaces/{workspace_id}/assets/{asset_id}",
        json={"title": "我为什么不再追 AI 热点（修订）", "summary": "更新后的摘要"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["title"].endswith("（修订）")
    assert patched.json()["summary"] == "更新后的摘要"

    versioned = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/{asset_id}/versions",
        json={"body": "这是第二版正文。", "change_summary": "补一段"},
    )
    assert versioned.status_code == 201, versioned.text
    assert versioned.json()["current_version_number"] == 2
    assert versioned.json()["current_version"]["body"] == "这是第二版正文。"

    ready = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/{asset_id}/ready",
        json={"note": "可以对外"},
    )
    assert ready.status_code == 200, ready.text
    assert ready.json()["status"] == "READY"
    assert ready.json()["ready_by"] is not None
    assert ready.json()["ready_at"] is not None

    # READY 后再改正文，回到 DRAFT，并清空署名。
    versioned_again = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/{asset_id}/versions",
        json={"body": "这是第三版正文。"},
    )
    assert versioned_again.status_code == 201, versioned_again.text
    assert versioned_again.json()["status"] == "DRAFT"
    assert versioned_again.json()["ready_by"] is None

    archived = await client.post(f"{API}/workspaces/{workspace_id}/assets/{asset_id}/archive")
    assert archived.status_code == 200, archived.text
    assert archived.json()["status"] == "ARCHIVED"

    restored = await client.post(f"{API}/workspaces/{workspace_id}/assets/{asset_id}/restore")
    assert restored.status_code == 200, restored.text
    assert restored.json()["status"] == "DRAFT"


async def test_asset_parent_and_versions(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    parent = await client.post(
        f"{API}/workspaces/{workspace_id}/assets",
        json={"title": "母资产", "body": "母资产正文", "asset_type": "ARTICLE"},
    )
    assert parent.status_code == 201, parent.text
    parent_id = parent.json()["id"]

    child = await client.post(
        f"{API}/workspaces/{workspace_id}/assets",
        json={
            "title": "子资产",
            "body": "子资产正文",
            "asset_type": "POST",
            "asset_kind": "DERIVED",
            "parent_asset_id": parent_id,
        },
    )
    assert child.status_code == 201, child.text
    assert child.json()["parent_asset_id"] == parent_id

    versions = await client.get(
        f"{API}/workspaces/{workspace_id}/assets/{parent_id}/versions"
    )
    assert versions.status_code == 200, versions.text
    assert len(versions.json()) == 1


async def test_asset_other_user_blocked(
    client: AsyncClient, workspace: dict, auth_headers
) -> None:
    workspace_id = workspace["id"]
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/assets",
        json={"title": "私有资产", "body": "正文", "asset_type": "NOTE"},
    )
    assert created.status_code == 201, created.text
    asset_id = created.json()["id"]

    other = await client.post(
        f"{API}/dev/users",
        json={"email": f"asset-other-{uuid4()}@xing.test", "display_name": "Other"},
    )
    assert other.status_code == 201, other.text
    headers = await auth_headers(UUID(other.json()["id"]))

    listed = await client.get(f"{API}/workspaces/{workspace_id}/assets", headers=headers)
    assert listed.status_code == 404
    fetched = await client.get(
        f"{API}/workspaces/{workspace_id}/assets/{asset_id}", headers=headers
    )
    assert fetched.status_code == 404

async def test_asset_without_version_cannot_be_ready(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/assets",
        json={"title": "只有标题的资产", "asset_type": "NOTE"},
    )
    assert created.status_code == 201, created.text
    asset_id = created.json()["id"]
    assert created.json()["current_version"] is None

    ready = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/{asset_id}/ready", json={}
    )
    assert ready.status_code == 409
    assert ready.json()["code"] == "ASSET_EMPTY"

async def test_import_text_indexes_content_chunks(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    body = (
        "我认为内容资产的核心不是生成，而是判断。"
        "判断需要三个东西：我是谁、我凭什么说、别人在怎么说。"
        "如果没有这三样，生成越快，废话越多。"
    ) * 30
    imported = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/import",
        json={
            "title": "内容资产的核心是判断",
            "text": body,
            "asset_type": "NOTE",
            "asset_kind": "SOURCE",
            "summary": "导入测试",
            "source_type": "PASTE",
        },
    )
    assert imported.status_code == 201, imported.text
    payload = imported.json()
    assert payload["chunks"] >= 1
    asset_id = payload["asset"]["id"]
    assert payload["asset"]["current_version"]["body"] == body

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        count = (
            await conn.execute(
                text("select count(*) from content_chunks where content_id = :id"),
                {"id": asset_id},
            )
        ).scalar_one()
    await admin.dispose()
    assert count == payload["chunks"]

async def test_import_file_indexes_content_chunks(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    body = ("文件导入也应该进入 content_chunks。" * 40).encode()
    imported = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/import-file",
        files={"file": ("old-note.txt", body, "text/plain")},
    )
    assert imported.status_code == 201, imported.text
    payload = imported.json()
    assert payload["chunks"] >= 1
    assert payload["asset"]["source_type"] == "UPLOAD"
    assert payload["asset"]["current_version"]["body"]


async def test_import_url_uses_parser(
    client: AsyncClient, workspace: dict, monkeypatch
) -> None:
    from xing.knowledge.parser import FetchedPage, ParsedDocument
    from xing.services import ingest_service

    workspace_id = workspace["id"]
    body = "网页正文也应该被切成检索块。" * 40

    async def fake_fetch(url: str) -> FetchedPage:
        return FetchedPage(html=b"<html></html>", final_url=url)

    def fake_parse(data: bytes, filename: str, mime: str) -> ParsedDocument:
        return ParsedDocument(text=body, title="网页标题", kind="HTML")

    monkeypatch.setattr(ingest_service, "fetch_html", fake_fetch)
    monkeypatch.setattr(ingest_service, "parse_document", fake_parse)

    imported = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/import-url",
        json={"url": "https://example.com/article"},
    )
    assert imported.status_code == 201, imported.text
    payload = imported.json()
    assert payload["chunks"] >= 1
    assert payload["asset"]["title"] == "网页标题"
    assert payload["asset"]["source_type"] == "URL"
    assert payload["asset"]["source_ref"] == "https://example.com/article"

async def test_variant_creation_and_listing(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    parent = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/import",
        json={
            "title": "母资产",
            "text": "母资产正文，应该被复制到变体。" * 20,
            "asset_type": "ARTICLE",
            "asset_kind": "SOURCE",
            "source_type": "PASTE",
        },
    )
    assert parent.status_code == 201, parent.text
    parent_asset = parent.json()["asset"]

    variant = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/{parent_asset['id']}/variants",
        json={"title": "母资产 · 帖子版", "asset_type": "POST"},
    )
    assert variant.status_code == 201, variant.text
    row = variant.json()
    assert row["parent_asset_id"] == parent_asset["id"]
    assert row["asset_kind"] == "DERIVED"
    assert row["asset_type"] == "POST"
    assert row["current_version"]["body"] == parent_asset["current_version"]["body"]

    listed = await client.get(
        f"{API}/workspaces/{workspace_id}/assets/{parent_asset['id']}/variants"
    )
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()] == [row["id"]]


async def test_patch_rejects_explicit_null_for_non_nullable_fields(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/assets",
        json={"title": "可空校验", "summary": "原摘要", "asset_type": "NOTE"},
    )
    assert created.status_code == 201, created.text
    asset_id = created.json()["id"]

    for field in ("title", "asset_type", "visibility", "language", "asset_kind"):
        response = await client.patch(
            f"{API}/workspaces/{workspace_id}/assets/{asset_id}",
            json={field: None},
        )
        assert response.status_code == 422, (field, response.text)

    cleared = await client.patch(
        f"{API}/workspaces/{workspace_id}/assets/{asset_id}",
        json={"summary": None, "collection_id": None, "source_ref": None},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["summary"] is None
    assert cleared.json()["collection_id"] is None
    assert cleared.json()["source_ref"] is None


async def test_import_file_accepts_metadata_in_one_request(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    collection = await client.post(
        f"{API}/workspaces/{workspace_id}/collections",
        json={"name": "导入集合", "kind": "PROJECT"},
    )
    assert collection.status_code == 201, collection.text
    collection_id = collection.json()["id"]

    body = ("文件导入元数据一次提交。" * 40).encode()
    imported = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/import-file",
        files={"file": ("note.txt", body, "text/plain")},
        data={
            "title": "自定义文件标题",
            "summary": "导入摘要",
            "collection_id": collection_id,
            "visibility": "PRIVATE",
            "language": "en",
        },
    )
    assert imported.status_code == 201, imported.text
    asset = imported.json()["asset"]
    assert asset["title"] == "自定义文件标题"
    assert asset["summary"] == "导入摘要"
    assert asset["collection_id"] == collection_id
    assert asset["visibility"] == "PRIVATE"
    assert asset["language"] == "en"


async def test_import_url_accepts_metadata(
    client: AsyncClient, workspace: dict, monkeypatch
) -> None:
    from xing.knowledge.parser import FetchedPage, ParsedDocument
    from xing.services import ingest_service

    workspace_id = workspace["id"]
    collection = await client.post(
        f"{API}/workspaces/{workspace_id}/collections",
        json={"name": "网页集合", "kind": "SERIES"},
    )
    assert collection.status_code == 201, collection.text

    async def fake_fetch(url: str) -> FetchedPage:
        return FetchedPage(html=b"<html></html>", final_url=url)

    def fake_parse(data: bytes, filename: str, mime: str) -> ParsedDocument:
        return ParsedDocument(text="网页正文。" * 80, title="解析标题", kind="HTML")

    monkeypatch.setattr(ingest_service, "fetch_html", fake_fetch)
    monkeypatch.setattr(ingest_service, "parse_document", fake_parse)

    imported = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/import-url",
        json={
            "url": "https://example.com/meta",
            "title": "自定义网页标题",
            "summary": "网页摘要",
            "collection_id": collection.json()["id"],
            "visibility": "SHARED",
            "language": "zh",
        },
    )
    assert imported.status_code == 201, imported.text
    asset = imported.json()["asset"]
    assert asset["title"] == "自定义网页标题"
    assert asset["summary"] == "网页摘要"
    assert asset["collection_id"] == collection.json()["id"]
    assert asset["visibility"] == "SHARED"


async def test_list_assets_searches_tags_and_paginates(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    created_ids: list[str] = []
    for index in range(3):
        response = await client.post(
            f"{API}/workspaces/{workspace_id}/assets",
            json={"title": f"分页资产 {index}", "asset_type": "NOTE"},
        )
        assert response.status_code == 201, response.text
        created_ids.append(response.json()["id"])

    tag = await client.post(
        f"{API}/workspaces/{workspace_id}/taxonomy/tags",
        json={"dimension": "TOPIC", "name": "深度报道"},
    )
    assert tag.status_code == 201, tag.text
    tagged = await client.put(
        f"{API}/workspaces/{workspace_id}/assets/{created_ids[0]}/tags",
        json={"tag_ids": [tag.json()["id"]]},
    )
    assert tagged.status_code == 200, tagged.text

    found = await client.get(
        f"{API}/workspaces/{workspace_id}/assets", params={"q": "深度"}
    )
    assert found.status_code == 200, found.text
    assert [row["id"] for row in found.json()] == [created_ids[0]]

    full = await client.get(
        f"{API}/workspaces/{workspace_id}/assets", params={"limit": 10}
    )
    full_ids = [row["id"] for row in full.json()]
    assert len(full_ids) == 3
    page = await client.get(
        f"{API}/workspaces/{workspace_id}/assets",
        params={"limit": 2, "offset": 1},
    )
    assert page.status_code == 200, page.text
    assert [row["id"] for row in page.json()] == full_ids[1:3]


async def test_versions_and_variants_enqueue_reindex(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/assets",
        json={"title": "自动重索引", "body": "第一版正文。" * 30, "asset_type": "NOTE"},
    )
    assert created.status_code == 201, created.text
    asset_id = created.json()["id"]

    versioned = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/{asset_id}/versions",
        json={"body": "第二版正文。" * 30},
    )
    assert versioned.status_code == 201, versioned.text
    assert versioned.json()["current_version_number"] == 2

    variant = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/{asset_id}/variants",
        json={"title": "变体", "asset_type": "POST"},
    )
    assert variant.status_code == 201, variant.text
    variant_id = variant.json()["id"]

    async with privileged_worker_session() as session:
        tasks = (
            await session.scalars(
                select(Task)
                .where(
                    Task.workspace_id == UUID(workspace_id),
                    Task.task_type == "reindex_content",
                )
                .order_by(Task.id)
            )
        ).all()

    by_content: dict[str, list[Task]] = {}
    for task in tasks:
        content_id = str((task.input or {}).get("content_id"))
        by_content.setdefault(content_id, []).append(task)

    assert [task.dedup_key for task in by_content.get(asset_id, [])] == [
        f"reindex_content:{asset_id}:v1",
        f"reindex_content:{asset_id}:v2",
    ]
    assert [task.dedup_key for task in by_content.get(variant_id, [])] == [
        f"reindex_content:{variant_id}:v1"
    ]
