"""Additive collection membership API contracts."""

from __future__ import annotations

from uuid import uuid4

from xing.core.dev_identity import ensure_dev_identity


async def test_collection_membership_lists_assets_and_scopes_creation(client):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"

    content = await client.post(
        f"{base}/contents", json={"title": "集合成员", "body": "这是一篇集合成员。"}
    )
    assert content.status_code == 201, content.text
    content_id = content.json()["id"]

    collection = await client.post(
        f"{base}/collections", json={"name": f"集合测试-{uuid4().hex[:8]}", "kind": "PROJECT"}
    )
    assert collection.status_code == 201, collection.text
    collection_id = collection.json()["id"]

    added = await client.post(f"{base}/collections/{collection_id}/items/{content_id}")
    assert added.status_code == 204, added.text

    assets = await client.get(f"{base}/collections/{collection_id}/assets")
    assert assets.status_code == 200, assets.text
    assert [item["id"] for item in assets.json()] == [content_id]

    preview = await client.post(
        f"{base}/creative/scope/preview",
        json={"mode": "COLLECTION", "ids": [collection_id]},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["asset_ids"] == [content_id]

    removed = await client.delete(f"{base}/collections/{collection_id}/items/{content_id}")
    assert removed.status_code == 204, removed.text
    assets_after = await client.get(f"{base}/collections/{collection_id}/assets")
    assert assets_after.status_code == 200, assets_after.text
    assert assets_after.json() == []
