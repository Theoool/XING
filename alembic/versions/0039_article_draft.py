"""S3.4b: article draft Skill from a BRIEF asset."""

from __future__ import annotations

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0039_article_draft"
down_revision: str | None = "0038_article_brief"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    evidence_item = {
        "type": "object",
        "properties": {
            "source_asset_id": {"type": "string"},
            "source_version": {"type": "integer"},
            "title": {"type": "string"},
            "evidence_mode": {"type": "string", "enum": ["ATOMS", "BODY"]},
            "body": {"type": "string"},
            "body_truncated": {"type": "boolean"},
            "atom_count": {"type": "integer"},
            "coverage_ratio": {"type": "number"},
            "atoms": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "atom_id": {"type": "string"},
                        "kind": {"type": "string"},
                        "statement": {"type": "string"},
                        "quote": {"type": "string"},
                    },
                    "required": ["atom_id", "kind", "statement", "quote"],
                    "additionalProperties": False,
                },
            },
        },
        "required": [
            "source_asset_id",
            "source_version",
            "title",
            "evidence_mode",
            "body",
            "body_truncated",
            "atom_count",
            "coverage_ratio",
            "atoms",
        ],
        "additionalProperties": False,
    }
    evidence_input = {
        "type": "object",
        "properties": {"brief_asset_id": {"type": "string"}},
        "required": ["brief_asset_id"],
        "additionalProperties": False,
    }
    evidence_output = {
        "type": "object",
        "properties": {
            "brief_asset_id": {"type": "string"},
            "brief": {"type": "object"},
            "source_count": {"type": "integer"},
            "sources": {"type": "array", "items": evidence_item},
        },
        "required": ["brief_asset_id", "brief", "source_count", "sources"],
        "additionalProperties": False,
    }
    tool_id = bind.execute(
        sa.text(
            """
            INSERT INTO tools
                (workspace_id, key, name, description, kind, side_effect,
                 status, current_version)
            VALUES
                (NULL, 'brief.evidence', 'Read Brief Evidence',
                 'Return a brief plus evidence for every source asset in it.',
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
                 'xing.tools.brief:evidence', 30000, '{}'::jsonb)
            """
        ),
        {
            "tool_id": tool_id,
            "input_schema": json.dumps(evidence_input, ensure_ascii=False),
            "output_schema": json.dumps(evidence_output, ensure_ascii=False),
        },
    )

    input_schema = {
        "type": "object",
        "properties": {
            "brief_asset_id": {"type": "string"},
            "instruction": {"type": "string", "maxLength": 2000},
            "target_chars": {"type": "integer", "minimum": 800, "maximum": 20000},
        },
        "required": ["brief_asset_id"],
        "additionalProperties": False,
    }
    output_schema = {
        "type": "object",
        "properties": {
            "title": {"type": "string", "minLength": 1, "maxLength": 120},
            "body": {"type": "string", "minLength": 1, "maxLength": 50000},
            "facts_used": {
                "type": "array",
                "minItems": 1,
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
        },
        "required": ["title", "body", "facts_used", "self_check"],
        "additionalProperties": False,
    }
    definition = {
        "key": "article.draft",
        "version": 1,
        "steps": [
            {
                "type": "tool",
                "tool": "brief.evidence",
                "input": {"brief_asset_id": "$input.brief_asset_id"},
            },
            {"type": "model", "purpose": "GENERATE"},
        ],
        "guards": ["evidence_only", "no_new_facts", "target_length"],
        "stub_shape": {
            "title": "str",
            "body": "str",
            "facts_used": [{"claim": "str", "quote": "str"}],
            "self_check": {"within_length": "bool", "no_new_facts": "bool"},
        },
        "routing": {
            "genre": "ARTICLE",
            "channel": "GENERIC",
            "objective": "WRITE",
            "evidence_policy": "ASSET_ONLY",
            "language": "zh",
            "input_shape": "BRIEF",
            "risk": "LOW",
            "quality_profile": "LONG_FORM",
        },
    }
    prompt = (
        "Write a complete article from PREVIOUS_STEP_OUTPUT. Follow the brief outline "
        "and voice. Use only facts present in PREVIOUS_STEP_OUTPUT.sources. Every "
        "facts_used.quote must be exact source text and every nested quote must refer "
        "to one of those facts. If evidence is insufficient, do not invent it; write "
        "the gap explicitly. Return JSON only."
    )
    skill_id = bind.execute(
        sa.text(
            """
            INSERT INTO skills
                (workspace_id, key, name, description, status, current_version)
            VALUES
                (NULL, 'article.draft', 'Article Draft',
                 'Write a complete source-grounded article from a BRIEF asset.',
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
                 ARRAY['brief.evidence']::text[], CAST(:model_policy AS jsonb),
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
                {"purpose": "GENERATE", "temperature": 0.5}, ensure_ascii=False
            ),
            "budget": json.dumps(
                {
                    "max_cost": "1.2",
                    "max_steps": 3,
                    "max_tokens": 150000,
                    "max_output_tokens": 6000,
                },
                ensure_ascii=False,
            ),
        },
    )


def downgrade() -> None:
    op.execute("DELETE FROM skills WHERE workspace_id IS NULL AND key = 'article.draft'")
    op.execute("DELETE FROM tools WHERE workspace_id IS NULL AND key = 'brief.evidence'")
