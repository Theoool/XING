"""S5 profile derivation, style profile and opinion map contracts."""

from __future__ import annotations

from xing.core.dev_identity import ensure_dev_identity
from xing.db.worker import privileged_worker_session
from xing.models.knowledge import KnowledgeItem


async def test_ip_profile_style_and_opinion_map(client):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"

    asset_ids: list[str] = []
    for title, body in [
        ("签字权的真空", "签字不是技术判断，是责任转嫁。"),
        ("流程为什么稀释责任", "流程会让责任扩散到没有人负责。"),
    ]:
        created = await client.post(f"{base}/contents", json={"title": title, "body": body})
        assert created.status_code == 201, created.text
        asset_ids.append(created.json()["id"])

    async with privileged_worker_session() as session:
        session.add_all(
            [
                KnowledgeItem(
                    workspace_id=identity.workspace_id,
                    source_asset_id=asset_id,
                    source_version_number=1,
                    kind="OPINION",
                    body="签字是责任转嫁。",
                    evidence_quote="签字不是技术判断，是责任转嫁。",
                )
                for asset_id in asset_ids
            ]
        )
        await session.commit()

    style = await client.post(
        f"{base}/ip-profiles/style-profile", json={"asset_ids": asset_ids}
    )
    assert style.status_code == 200, style.text
    assert style.json()["sample_count"] == 2
    assert style.json()["metrics"]["sentence_count"] >= 1

    # 旧的同步「反推草稿」入口已删除；画像只能走带证据的异步 Recipe。
    removed = await client.post(
        f"{base}/ip-profiles/derive", json={"asset_ids": asset_ids}
    )
    assert removed.status_code in (404, 405), removed.text

    opinions = await client.get(f"{base}/ip-profiles/opinion-map")
    assert opinions.status_code == 200, opinions.text
    points = opinions.json()
    assert len(points) >= 2
    assert {point["content_id"] for point in points} >= set(asset_ids)
    assert all(point["statement"] for point in points)
