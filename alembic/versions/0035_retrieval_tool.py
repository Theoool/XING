"""S3 capability: expose mixed retrieval as a whitelisted Tool."""

from __future__ import annotations

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0035_retrieval_tool"
down_revision: str | None = "0034_variant_post_skill"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    input_schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "minLength": 1},
            "k": {"type": "integer", "minimum": 1, "maximum": 20},
        },
        "required": ["query"],
        "additionalProperties": False,
    }
    output_schema = {
        "type": "object",
        "properties": {
            "hits": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "chunk_id": {"type": "string"},
                        "score": {"type": "number"},
                        "content": {"type": "string"},
                        "item_title": {"type": "string"},
                        "source_asset_id": {"type": ["string", "null"]},
                    },
                    "required": [
                        "chunk_id",
                        "score",
                        "content",
                        "item_title",
                        "source_asset_id",
                    ],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["hits"],
        "additionalProperties": False,
    }
    tool_id = bind.execute(
        sa.text(
            """
            INSERT INTO tools
                (workspace_id, key, name, description, kind, side_effect,
                 status, current_version)
            VALUES
                (NULL, 'retrieval.search', 'Retrieval Search',
                 'Hybrid vector + full-text search over workspace knowledge chunks.',
                 'INTERNAL', 'READ', 'ACTIVE', 1)
            RETURNING id
            """
        )
    ).scalar_one()
    bind.execute(
        sa.text(
            """
            INSERT INTO tool_versions
                (tool_id, version, input_schema, output_schema, handler_key,
                 timeout_ms, cost_policy)
            VALUES
                (:tool_id, 1, CAST(:input_schema AS jsonb), CAST(:output_schema AS jsonb),
                 'xing.tools.retrieval:search', 30000, '{}'::jsonb)
            """
        ),
        {
            "tool_id": tool_id,
            "input_schema": json.dumps(input_schema, ensure_ascii=False),
            "output_schema": json.dumps(output_schema, ensure_ascii=False),
        },
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM tools WHERE workspace_id IS NULL AND key = 'retrieval.search'"
    )
