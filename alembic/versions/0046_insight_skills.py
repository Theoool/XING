"""Register profile-evidence and opinion-map Skills."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0046_insight_skills"
down_revision: str | None = "0045_task_retry"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


PROFILE_INPUT = {
    "type": "object",
    "properties": {
        "asset_ids": {
            "type": "array",
            "minItems": 1,
            "maxItems": 20,
            "items": {"type": "string"},
        },
        "instruction": {"type": "string", "maxLength": 2000},
    },
    "required": ["asset_ids"],
    "additionalProperties": False,
}

_REF = {
    "type": "object",
    "properties": {
        "asset_id": {"type": "string"},
        "quote": {"type": "string", "minLength": 2},
        "note": {"type": ["string", "null"]},
    },
    "required": ["asset_id", "quote", "note"],
    "additionalProperties": False,
}
_PROFILE_FIELD_KEYS = (
    "headline",
    "bio",
    "domain",
    "positioning",
    "differentiation",
    "target_audience",
    "audience_pain",
    "business_goal",
    "voice",
)
PROFILE_OUTPUT = {
    "type": "object",
    "properties": {
        "display_name": {"type": "string", "minLength": 1, "maxLength": 100},
        "headline": {"type": ["string", "null"], "maxLength": 200},
        "bio": {"type": ["string", "null"]},
        "domain": {"type": ["string", "null"], "maxLength": 100},
        "positioning": {"type": ["string", "null"]},
        "differentiation": {"type": ["string", "null"]},
        "target_audience": {"type": ["string", "null"]},
        "audience_pain": {"type": ["string", "null"]},
        "business_goal": {"type": ["string", "null"]},
        "voice": {"type": "object"},
        "evidence": {
            "type": "object",
            "properties": {key: {"type": "array", "items": _REF} for key in _PROFILE_FIELD_KEYS},
            "required": list(_PROFILE_FIELD_KEYS),
            "additionalProperties": False,
        },
    },
    "required": [
        "display_name",
        "headline",
        "bio",
        "domain",
        "positioning",
        "differentiation",
        "target_audience",
        "audience_pain",
        "business_goal",
        "voice",
        "evidence",
    ],
    "additionalProperties": False,
}

OPINION_INPUT = {
    "type": "object",
    "properties": {
        "asset_ids": {
            "type": "array",
            "minItems": 1,
            "maxItems": 20,
            "items": {"type": "string"},
        },
    },
    "required": ["asset_ids"],
    "additionalProperties": False,
}

_POINT = {
    "type": "object",
    "properties": {
        "asset_id": {"type": "string"},
        "quote": {"type": "string", "minLength": 2},
        "statement": {"type": "string", "minLength": 1},
    },
    "required": ["asset_id", "quote", "statement"],
    "additionalProperties": False,
}
OPINION_OUTPUT = {
    "type": "object",
    "properties": {
        "clusters": {
            "type": "array",
            "maxItems": 8,
            "items": {
                "type": "object",
                "properties": {
                    "cluster_key": {"type": "string", "minLength": 1},
                    "label": {"type": "string", "minLength": 1, "maxLength": 80},
                    "summary": {"type": "string", "minLength": 1},
                    "points": {"type": "array", "minItems": 1, "items": _POINT},
                },
                "required": ["cluster_key", "label", "summary", "points"],
                "additionalProperties": False,
            },
        },
        "changes": {
            "type": "array",
            "maxItems": 10,
            "items": {
                "type": "object",
                "properties": {
                    "cluster_key": {"type": "string"},
                    "change_type": {
                        "type": "string",
                        "enum": ["SHIFT", "REVERSAL", "REFINEMENT"],
                    },
                    "reason": {"type": "string", "minLength": 1},
                    "before": _POINT,
                    "after": _POINT,
                },
                "required": ["cluster_key", "change_type", "reason", "before", "after"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["clusters", "changes"],
    "additionalProperties": False,
}


def _insert_skill(
    bind: sa.Connection,
    *,
    key: str,
    name: str,
    description: str,
    input_schema: dict[str, Any],
    output_schema: dict[str, Any],
    prompt: str,
    definition: dict[str, Any],
) -> None:
    skill_id = bind.execute(
        sa.text(
            """
            INSERT INTO skills
                (workspace_id, key, name, description, status, current_version)
            VALUES (NULL, :key, :name, :description, 'ACTIVE', 1)
            RETURNING id
            """
        ),
        {"key": key, "name": name, "description": description},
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
                {"purpose": "ANALYZE", "temperature": 0.2}, ensure_ascii=False
            ),
            "budget": json.dumps(
                {
                    "max_cost": "1.0",
                    "max_steps": 3,
                    "max_tokens": 100000,
                    "max_output_tokens": 6000,
                },
                ensure_ascii=False,
            ),
        },
    )


def upgrade() -> None:
    bind = op.get_bind()
    profile_definition = {
        "key": "ip.profile",
        "version": 1,
        "steps": [
            {
                "type": "tool",
                "tool": "content.evidence_multi",
                "input": {"asset_ids": "$input.asset_ids"},
            },
            {"type": "model", "purpose": "ANALYZE"},
        ],
        "guards": ["evidence_substring", "field_evidence_min_2"],
        "routing": {
            "genre": "PROFILE",
            "channel": "INTERNAL",
            "evidence_policy": "ASSET_ONLY",
            "input_shape": "MULTI_ASSET",
            "risk": "LOW",
        },
    }
    _insert_skill(
        bind,
        key="ip.profile",
        name="IP Profile Evidence",
        description="Derive an editable IP profile with field-level asset quotes.",
        input_schema=PROFILE_INPUT,
        output_schema=PROFILE_OUTPUT,
        prompt=(
            "Read the supplied source assets and derive the creator's editable IP profile. "
            "Every textual field must cite at least two exact quotes from the sources; use the "
            "same asset_id and a verbatim quote from PREVIOUS_STEP_OUTPUT.sources. Never invent "
            "a quote or a fact. If a field cannot be supported, leave it null and return an empty "
            "evidence array for it. voice should describe tone, rhythm, first-person tendency and "
            "preferred/banned expressions. Return only the JSON object."
        ),
        definition=profile_definition,
    )

    opinion_definition = {
        "key": "ip.opinion_map",
        "version": 1,
        "steps": [
            {
                "type": "tool",
                "tool": "content.evidence_multi",
                "input": {"asset_ids": "$input.asset_ids"},
            },
            {"type": "model", "purpose": "ANALYZE"},
        ],
        "guards": ["evidence_substring", "temporal_order"],
        "routing": {
            "genre": "OPINION_MAP",
            "channel": "INTERNAL",
            "evidence_policy": "ASSET_ONLY",
            "input_shape": "MULTI_ASSET",
            "risk": "MEDIUM",
        },
    }
    _insert_skill(
        bind,
        key="ip.opinion_map",
        name="IP Opinion Map",
        description="Cluster recurring opinions and detect past/current shifts with quotes.",
        input_schema=OPINION_INPUT,
        output_schema=OPINION_OUTPUT,
        prompt=(
            "Read the supplied assets. Cluster opinions that discuss the same underlying "
            "question. For each cluster return a short label, a summary and the supporting "
            "quotes. Then compare earlier and later opinions inside each cluster. Report only "
            "SHIFT, REVERSAL or REFINEMENT changes where both sides have exact quotes from the "
            "sources. Do not infer dates; the runtime supplies them. Return only the JSON object."
        ),
        definition=opinion_definition,
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM skills WHERE workspace_id IS NULL "
        "AND key IN ('ip.profile','ip.opinion_map')"
    )
