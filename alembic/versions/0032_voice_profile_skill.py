"""S3.0b: deterministic voice-profile capability.

The first real capability does not call an LLM. It measures the user's own
assets with a deterministic tool, which makes the result reproducible and
gives later writing Skills a versioned profile to consume.
"""

from __future__ import annotations

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0032_voice_profile_skill"
down_revision: str | None = "0031_skill_execution"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    input_schema = {
        "type": "object",
        "properties": {
            "asset_ids": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "maxItems": 10,
            }
        },
        "required": ["asset_ids"],
        "additionalProperties": False,
    }
    output_schema = {
        "type": "object",
        "properties": {
            "sample_count": {"type": "integer"},
            "confidence": {"type": "number"},
            "metrics": {
                "type": "object",
                "properties": {
                    "char_count": {"type": "integer"},
                    "sentence_count": {"type": "integer"},
                    "avg_sentence_chars": {"type": "number"},
                    "sentence_length_std": {"type": "number"},
                    "paragraph_count": {"type": "integer"},
                    "avg_paragraph_chars": {"type": "number"},
                    "first_person_rate": {"type": "number"},
                    "question_rate": {"type": "number"},
                    "exclamation_rate": {"type": "number"},
                },
                "required": [
                    "char_count",
                    "sentence_count",
                    "avg_sentence_chars",
                    "sentence_length_std",
                    "paragraph_count",
                    "avg_paragraph_chars",
                    "first_person_rate",
                    "question_rate",
                    "exclamation_rate",
                ],
                "additionalProperties": False,
            },
            "top_terms": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "term": {"type": "string"},
                        "count": {"type": "integer"},
                    },
                    "required": ["term", "count"],
                    "additionalProperties": False,
                },
            },
            "traits": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["sample_count", "confidence", "metrics", "top_terms", "traits"],
        "additionalProperties": False,
    }

    tool_id = bind.execute(
        sa.text(
            """
            INSERT INTO tools
                (workspace_id, key, name, description, kind, side_effect,
                 status, current_version)
            VALUES
                (NULL, 'style.measure', 'Measure Style',
                 'Measure sentence, paragraph, person, question and vocabulary signals.',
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
                 'xing.tools.style:measure', 10000, '{}'::jsonb)
            """
        ),
        {
            "tool_id": tool_id,
            "input_schema": json.dumps(input_schema, ensure_ascii=False),
            "output_schema": json.dumps(output_schema, ensure_ascii=False),
        },
    )

    skill_id = bind.execute(
        sa.text(
            """
            INSERT INTO skills
                (workspace_id, key, name, description, status, current_version)
            VALUES
                (NULL, 'voice.profile', 'Voice Profile',
                 'Build a deterministic voice profile from 1-10 owned assets.',
                 'ACTIVE', 1)
            RETURNING id
            """
        )
    ).scalar_one()
    definition = {
        "key": "voice.profile",
        "version": 1,
        "steps": [{"type": "tool", "tool": "style.measure"}],
        "guards": ["min_sample_confidence"],
        "routing": {
            "genre": "UTILITY",
            "channel": "GENERIC",
            "objective": "VOICE_PROFILE",
            "evidence_policy": "ASSET_ONLY",
            "language": "zh",
            "input_shape": "MULTI_ASSET",
            "risk": "LOW",
            "quality_profile": "STANDARD",
        },
    }
    bind.execute(
        sa.text(
            """
            INSERT INTO skill_versions
                (skill_id, version, definition, input_schema, output_schema,
                 prompt_fragments, tool_allowlist, model_policy, budget)
            VALUES
                (:skill_id, 1, CAST(:definition AS jsonb), CAST(:input_schema AS jsonb),
                 CAST(:output_schema AS jsonb), '{}'::jsonb, ARRAY['style.measure']::text[],
                 '{}'::jsonb, CAST(:budget AS jsonb))
            """
        ),
        {
            "skill_id": skill_id,
            "definition": json.dumps(definition, ensure_ascii=False),
            "input_schema": json.dumps(input_schema, ensure_ascii=False),
            "output_schema": json.dumps(output_schema, ensure_ascii=False),
            "budget": json.dumps(
                {"max_cost": "0", "max_steps": 2, "max_tokens": 1000},
                ensure_ascii=False,
            ),
        },
    )


def downgrade() -> None:
    op.execute("DELETE FROM skills WHERE workspace_id IS NULL AND key = 'voice.profile'")
    op.execute("DELETE FROM tools WHERE workspace_id IS NULL AND key = 'style.measure'")
