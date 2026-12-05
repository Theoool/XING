"""S3.1: first real content Skill, long-form asset -> platform post."""

from __future__ import annotations

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0034_variant_post_skill"
down_revision: str | None = "0033_variant_group"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    input_schema = {
        "type": "object",
        "properties": {
            "source_asset_id": {"type": "string"},
            "instruction": {"type": "string", "maxLength": 2000},
            "target_format": {"type": "string"},
            "audience": {"type": "string"},
        },
        "required": ["source_asset_id"],
        "additionalProperties": False,
    }
    output_schema = {
        "type": "object",
        "properties": {
            "title": {"type": "string", "minLength": 1, "maxLength": 120},
            "body": {"type": "string", "minLength": 1},
            "facts_used": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "claim": {"type": "string"},
                        "quote": {"type": "string"},
                    },
                    "required": ["claim", "quote"],
                    "additionalProperties": False,
                },
            },
            "self_check": {
                "type": "object",
                "properties": {
                    "within_length": {"type": "boolean"},
                    "no_new_facts": {"type": "boolean"},
                },
                "required": ["within_length", "no_new_facts"],
                "additionalProperties": False,
            },
            "platform_fields": {
                "type": "object",
                "properties": {"cta": {"type": "string"}},
                "additionalProperties": False,
            },
        },
        "required": ["title", "body", "facts_used", "self_check", "platform_fields"],
        "additionalProperties": False,
    }
    definition = {
        "key": "variant.post",
        "version": 1,
        "steps": [
            {
                "type": "tool",
                "tool": "content.read",
                "input": {"asset_id": "$input.source_asset_id"},
            },
            {"type": "model", "purpose": "GENERATE"},
        ],
        "guards": ["no_new_facts", "inherit_evidence", "target_length"],
        "stub_shape": {
            "title": "str",
            "body": "str",
            "facts_used": [{"claim": "str", "quote": "str"}],
            "self_check": {"within_length": "bool", "no_new_facts": "bool"},
            "platform_fields": {"cta": "str"},
        },
        "routing": {
            "genre": "POST",
            "channel": "GENERIC",
            "objective": "REPURPOSE",
            "evidence_policy": "ASSET_ONLY",
            "language": "zh",
            "input_shape": "SINGLE_ASSET",
            "risk": "LOW",
            "quality_profile": "SHORT_FORM",
        },
    }
    prompt = (
        "Rewrite the source asset into a platform-native post. Use only the facts, "
        "claims and examples present in PREVIOUS_STEP_OUTPUT.body. "
        "The post must have a different first screen, structure and evidence order "
        "from the source; shortening alone is a failure. Every item in facts_used "
        "must use an exact quote from the source body. Do not invent numbers, names, "
        "dates or outcomes. If a claim cannot be supported, omit it."
    )

    skill_id = bind.execute(
        sa.text(
            """
            INSERT INTO skills
                (workspace_id, key, name, description, status, current_version)
            VALUES
                (NULL, 'variant.post', 'Platform Post Variant',
                 'Turn one long-form asset into a platform-native post with source-grounded facts.',
                 'ACTIVE', 1)
            RETURNING id
            """
        )
    ).scalar_one()
    bind.execute(
        sa.text(
            """
            INSERT INTO skill_versions
                (skill_id, version, definition, input_schema, output_schema,
                 prompt_fragments, tool_allowlist, model_policy, budget)
            VALUES
                (:skill_id, 1, CAST(:definition AS jsonb), CAST(:input_schema AS jsonb),
                 CAST(:output_schema AS jsonb), CAST(:prompt_fragments AS jsonb),
                 ARRAY['content.read']::text[], CAST(:model_policy AS jsonb),
                 CAST(:budget AS jsonb))
            """
        ),
        {
            "skill_id": skill_id,
            "definition": json.dumps(definition, ensure_ascii=False),
            "input_schema": json.dumps(input_schema, ensure_ascii=False),
            "output_schema": json.dumps(output_schema, ensure_ascii=False),
            "prompt_fragments": json.dumps({"generate": prompt}, ensure_ascii=False),
            "model_policy": json.dumps(
                {"purpose": "GENERATE", "temperature": 0.4}, ensure_ascii=False
            ),
            "budget": json.dumps(
                {
                    "max_cost": "0.5",
                    "max_steps": 3,
                    "max_tokens": 60000,
                    "max_output_tokens": 2000,
                },
                ensure_ascii=False,
            ),
        },
    )


def downgrade() -> None:
    op.execute("DELETE FROM skills WHERE workspace_id IS NULL AND key = 'variant.post'")
