"""Memory graph projection.

PostgreSQL remains the source of truth. This module produces a small,
Neo4j-free graph view (nodes + edges) that can be rendered in the UI or fed to
Graphiti later. No Graphiti/Neo4j dependency is imported at runtime.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.config import settings
from xing.models.memory import MemoryItem


def _entity_label(entity: Any) -> str:
    if isinstance(entity, dict):
        value = entity.get("name") or entity.get("value") or entity.get("id")
        return str(value or json.dumps(entity, ensure_ascii=False, sort_keys=True))
    return str(entity)


async def export_graph(
    session: AsyncSession, *, workspace_id: UUID, user_id: UUID
) -> dict[str, Any]:
    rows = (
        (
            await session.execute(
                select(MemoryItem).where(
                    MemoryItem.workspace_id == workspace_id,
                    MemoryItem.status != "DELETED",
                    (MemoryItem.scope == "WORKSPACE") | (MemoryItem.user_id == user_id),
                )
            )
        )
        .scalars()
        .all()
    )

    nodes: dict[str, dict[str, Any]] = {}
    edges: dict[tuple[str, str, str], dict[str, Any]] = {}

    for item in rows:
        memory_node = f"memory:{item.id}"
        nodes[memory_node] = {
            "id": memory_node,
            "type": "MEMORY",
            "label": item.title,
            "kind": item.kind,
            "status": item.status,
            "importance": item.importance,
            "valid_from": item.valid_from.isoformat(),
            "valid_to": item.valid_to.isoformat() if item.valid_to else None,
        }
        for entity in item.entities or []:
            label = _entity_label(entity)
            entity_node = f"entity:{label}"
            nodes.setdefault(
                entity_node, {"id": entity_node, "type": "ENTITY", "label": label}
            )
            edges[(memory_node, entity_node, "MENTIONS")] = {
                "source": memory_node,
                "target": entity_node,
                "type": "MENTIONS",
            }
        if item.superseded_by:
            target = f"memory:{item.superseded_by}"
            edges[(memory_node, target, "SUPERSEDED_BY")] = {
                "source": memory_node,
                "target": target,
                "type": "SUPERSEDED_BY",
            }

    return {
        "nodes": list(nodes.values()),
        "edges": list(edges.values()),
        "graphiti_enabled": bool(settings.graphiti_enabled),
        "graphiti_url": settings.graphiti_url or None,
    }


def to_graphiti_episodes(graph: dict[str, Any]) -> list[dict[str, Any]]:
    """Convert the graph to episode-shaped JSON for a future Graphiti adapter.

    The shape is intentionally generic: ``{name, episode_body, source, uuid}``.
    Wiring this to Graphiti is a deployment decision (it needs Neo4j/FalkorDB),
    not a code dependency of the core service.
    """
    episodes: list[dict[str, Any]] = []
    for node in graph.get("nodes", []):
        if node.get("type") != "MEMORY":
            continue
        episodes.append(
            {
                "uuid": node["id"],
                "name": node.get("label") or node["id"],
                "source": "xing.memory",
                "episode_body": json.dumps(node, ensure_ascii=False),
            }
        )
    return episodes


__all__ = ["export_graph", "to_graphiti_episodes"]
