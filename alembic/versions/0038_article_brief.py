"""S3.4: source-grounded article brief Skill and multi-asset evidence tool."""

from __future__ import annotations

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0038_article_brief"
down_revision: str | None = "0037_fact_check"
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
    evidence_multi_input = {
        "type": "object",
        "properties": {
            "asset_ids": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "maxItems": 10,
            },
            "max_body_chars": {"type": "integer", "minimum": 1000, "maximum": 20000},
        },
        "required": ["asset_ids"],
        "additionalProperties": False,
    }
    evidence_multi_output = {
        "type": "object",
        "properties": {
            "source_count": {"type": "integer"},
            "sources": {"type": "array", "items": evidence_item},
        },
        "required": ["source_count", "sources"],
        "additionalProperties": False,
    }
    tool_id = bind.execute(
        sa.text(
            """
            INSERT INTO tools
                (workspace_id, key, name, description, kind, side_effect,
                 status, current_version)
            VALUES
                (NULL, 'content.evidence_multi', 'Read Multi-Asset Evidence',
                 'Return evidence ledgers for up to 10 source assets.',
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
                 'xing.tools.evidence:read_many', 20000, '{}'::jsonb)
            """
        ),
        {
            "tool_id": tool_id,
            "input_schema": json.dumps(evidence_multi_input, ensure_ascii=False),
            "output_schema": json.dumps(evidence_multi_output, ensure_ascii=False),
        },
    )

    input_schema = {
        "type": "object",
        "properties": {
            "topic": {"type": "string", "minLength": 1},
            "objective": {"type": "string", "minLength": 1},
            "audience": {"type": "string", "minLength": 1},
            "source_asset_ids": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "maxItems": 10,
            },
            "channel": {"type": "string"},
            "instruction": {"type": "string"},
        },
        "required": ["topic", "objective", "audience", "source_asset_ids"],
        "additionalProperties": False,
    }
    output_schema = {
        "type": "object",
        "properties": {
            "working_title": {"type": "string", "minLength": 1, "maxLength": 120},
            "goal": {"type": "string", "minLength": 1, "maxLength": 300},
            "audience": {"type": "string", "minLength": 1, "maxLength": 300},
            "audience_state": {"type": "string", "minLength": 1, "maxLength": 600},
            "angle": {"type": "string", "minLength": 1, "maxLength": 300},
            "thesis": {"type": "string", "minLength": 1, "maxLength": 400},
            "keywords": {"type": "array", "items": {"type": "string"}},
            "title_options": {
                "type": "array",
                "minItems": 8,
                "maxItems": 12,
                "items": {"type": "string"},
            },
            "hook": {"type": "string", "minLength": 1, "maxLength": 600},
            "outline": {
                "type": "array",
                "minItems": 3,
                "maxItems": 6,
                "items": {
                    "type": "object",
                    "properties": {
                        "heading": {"type": "string", "minLength": 1, "maxLength": 80},
                        "purpose": {"type": "string", "minLength": 1, "maxLength": 300},
                        "key_points": {
                            "type": "array",
                            "minItems": 1,
                            "maxItems": 5,
                            "items": {"type": "string"},
                        },
                        "evidence_refs": {"type": "array", "items": {"type": "integer"}},
                        "est_chars": {"type": "integer", "minimum": 0},
                    },
                    "required": ["heading", "purpose", "key_points", "evidence_refs", "est_chars"],
                    "additionalProperties": False,
                },
            },
            "story_beats": {"type": "array", "items": {"type": "string"}},
            "style": {"type": "string", "minLength": 1, "maxLength": 300},
            "cta": {"type": "string", "minLength": 1, "maxLength": 300},
            "risks": {"type": "array", "items": {"type": "string"}},
            "evidence_gaps": {"type": "array", "items": {"type": "string"}},
        },
        "required": [
            "working_title",
            "goal",
            "audience",
            "audience_state",
            "angle",
            "thesis",
            "keywords",
            "title_options",
            "hook",
            "outline",
            "story_beats",
            "style",
            "cta",
            "risks",
            "evidence_gaps",
        ],
        "additionalProperties": False,
    }
    definition = {
        "key": "article.brief",
        "version": 1,
        "steps": [
            {
                "type": "tool",
                "tool": "content.evidence_multi",
                "input": {"asset_ids": "$input.source_asset_ids"},
            },
            {"type": "model", "purpose": "GENERATE"},
        ],
        "guards": ["evidence_only", "evidence_gaps"],
        "stub_shape": {
            "working_title": "str",
            "goal": "str",
            "audience": "str",
            "audience_state": "str",
            "angle": "str",
            "thesis": "str",
            "keywords": ["str"],
            "title_options": "repeat:8:str",
            "hook": "str",
            "outline": [
                {
                    "heading": "str",
                    "purpose": "str",
                    "key_points": ["str"],
                    "evidence_refs": ["int"],
                    "est_chars": "int",
                }
            ],
            "story_beats": ["str"],
            "style": "str",
            "cta": "str",
            "risks": ["str"],
            "evidence_gaps": ["str"],
        },
        "routing": {
            "genre": "BRIEF",
            "channel": "GENERIC",
            "objective": "PLAN",
            "evidence_policy": "ASSET_ONLY",
            "language": "zh",
            "input_shape": "MULTI_ASSET",
            "risk": "LOW",
            "quality_profile": "STANDARD",
        },
    }
    prompt = (
        "Build an executable article brief from PREVIOUS_STEP_OUTPUT.sources. "
        "Synthesize only facts present in those source bodies or atoms. "
        "Every factual outline section must point to one or more source indexes in "
        "evidence_refs. Use a clear thesis, a real audience state, 8-12 title "
        "options, and a 3-6 section outline. List missing evidence explicitly in "
        "evidence_gaps; never fill gaps with invented facts."
    )
    skill_id = bind.execute(
        sa.text(
            """
            INSERT INTO skills
                (workspace_id, key, name, description, status, current_version)
            VALUES
                (NULL, 'article.brief', 'Article Brief',
                 'Turn selected assets into a source-grounded executable article brief.',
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
                 ARRAY['content.evidence_multi']::text[], CAST(:model_policy AS jsonb),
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
                    "max_cost": "0.8",
                    "max_steps": 3,
                    "max_tokens": 80000,
                    "max_output_tokens": 3000,
                },
                ensure_ascii=False,
            ),
        },
    )


def downgrade() -> None:
    op.execute("DELETE FROM skills WHERE workspace_id IS NULL AND key = 'article.brief'")
    op.execute(
        "DELETE FROM tools WHERE workspace_id IS NULL AND key = 'content.evidence_multi'"
    )
