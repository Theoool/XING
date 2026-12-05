"""S3.2b: evidence-aware post generation.

Adds content.evidence and upgrades variant.post to v3. The old v1/v2 rows stay
immutable; new runs point at v3. The tool supplies an atom ledger when it
covers enough of the source, otherwise it returns a bounded body fallback.
"""

from __future__ import annotations

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0036b_variant_evidence"
down_revision: str | None = "0036_variant_formats"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    evidence_input = {
        "type": "object",
        "properties": {
            "asset_id": {"type": "string"},
            "max_body_chars": {"type": "integer", "minimum": 1000, "maximum": 20000},
        },
        "required": ["asset_id"],
        "additionalProperties": False,
    }
    evidence_output = {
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
    tool_id = bind.execute(
        sa.text(
            """
            INSERT INTO tools
                (workspace_id, key, name, description, kind, side_effect,
                 status, current_version)
            VALUES
                (NULL, 'content.evidence', 'Read Content Evidence',
                 'Return source version plus validated atoms; fall back to bounded body.',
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
                 'xing.tools.evidence:read', 10000, '{}'::jsonb)
            """
        ),
        {
            "tool_id": tool_id,
            "input_schema": json.dumps(evidence_input, ensure_ascii=False),
            "output_schema": json.dumps(evidence_output, ensure_ascii=False),
        },
    )

    post_input = {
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
    post_output = {
        "type": "object",
        "properties": {
            "title": {"type": "string", "minLength": 1, "maxLength": 120},
            "body": {"type": "string", "minLength": 1, "maxLength": 320},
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
        "version": 3,
        "steps": [
            {
                "type": "tool",
                "tool": "content.evidence",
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
        "Write a platform-native post from PREVIOUS_STEP_OUTPUT. "
        "If evidence_mode is ATOMS, use only the atom statements and quotes; "
        "if evidence_mode is BODY, use the provided body. Keep body <=300 chars "
        "(hard cap 320). Every facts_used.quote must be exact source text, and "
        "every nested quote must point to one of those facts. Do not invent facts."
    )

    post_id = bind.execute(
        sa.text("SELECT id FROM skills WHERE workspace_id IS NULL AND key = 'variant.post'")
    ).scalar_one()
    bind.execute(
        sa.text(
            """
            INSERT INTO skill_versions
                (skill_id, version, definition, input_schema, output_schema,
                 prompt_fragments, tool_allowlist, model_policy, budget)
            VALUES
                (:skill_id, 3, CAST(:definition AS jsonb), CAST(:input_schema AS jsonb),
                 CAST(:output_schema AS jsonb), CAST(:prompt_fragments AS jsonb),
                 ARRAY['content.evidence']::text[], CAST(:model_policy AS jsonb),
                 CAST(:budget AS jsonb))
            """
        ),
        {
            "skill_id": post_id,
            "definition": json.dumps(definition, ensure_ascii=False),
            "input_schema": json.dumps(post_input, ensure_ascii=False),
            "output_schema": json.dumps(post_output, ensure_ascii=False),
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
    bind.execute(
        sa.text(
            "UPDATE skills SET current_version = 3, updated_at = now() "
            "WHERE workspace_id IS NULL AND key = 'variant.post'"
        )
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM skill_versions WHERE skill_id = "
        "(SELECT id FROM skills WHERE workspace_id IS NULL AND key = 'variant.post') "
        "AND version = 3"
    )
    op.execute(
        "UPDATE skills SET current_version = 2, updated_at = now() "
        "WHERE workspace_id IS NULL AND key = 'variant.post'"
    )
    op.execute(
        "DELETE FROM tools WHERE workspace_id IS NULL AND key = 'content.evidence'"
    )
