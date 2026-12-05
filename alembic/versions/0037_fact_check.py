"""S3.3: deterministic fact-check Tool for source/variant comparisons."""

from __future__ import annotations

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0037_fact_check"
down_revision: str | None = "0036b_variant_evidence"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    input_schema = {
        "type": "object",
        "properties": {
            "source_asset_id": {"type": "string"},
            "output": {"type": "object"},
        },
        "required": ["source_asset_id", "output"],
        "additionalProperties": False,
    }
    output_schema = {
        "type": "object",
        "properties": {
            "checked": {"type": "boolean"},
            "method": {"type": "string"},
            "checked_at": {"type": "string"},
            "source_version": {"type": "integer"},
            "conflicts": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "type": {"type": "string"},
                        "source": {"type": "string"},
                        "variant": {"type": "string"},
                        "sentence": {"type": "string"},
                    },
                    "required": ["type", "source", "variant", "sentence"],
                    "additionalProperties": False,
                },
            },
            "new_facts": {"type": "array", "items": {"type": "string"}},
            "unchecked": {"type": "array", "items": {"type": "string"}},
            "passed": {"type": "boolean"},
            "fact_count": {"type": "integer"},
        },
        "required": [
            "checked",
            "method",
            "checked_at",
            "source_version",
            "conflicts",
            "new_facts",
            "unchecked",
            "passed",
            "fact_count",
        ],
        "additionalProperties": False,
    }
    tool_id = bind.execute(
        sa.text(
            """
            INSERT INTO tools
                (workspace_id, key, name, description, kind, side_effect,
                 status, current_version)
            VALUES
                (NULL, 'fact.check', 'Fact Check',
                 'Compare numbers, dates and proper nouns between source and output.',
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
                 'xing.tools.factcheck:run', 10000, '{}'::jsonb)
            """
        ),
        {
            "tool_id": tool_id,
            "input_schema": json.dumps(input_schema, ensure_ascii=False),
            "output_schema": json.dumps(output_schema, ensure_ascii=False),
        },
    )


def downgrade() -> None:
    op.execute("DELETE FROM tools WHERE workspace_id IS NULL AND key = 'fact.check'")
