"""S3.2: note, script and summary variants; post v2 gets a hard body cap."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0036_variant_formats"
down_revision: str | None = "0035_retrieval_tool"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


INPUT_SCHEMA = {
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
COMMON_PROPERTIES = {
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
}
COMMON_REQUIRED = ["title", "body", "facts_used", "self_check", "platform_fields"]
TOOL_STEPS = [
    {
        "type": "tool",
        "tool": "content.read",
        "input": {"asset_id": "$input.source_asset_id"},
    },
    {"type": "model", "purpose": "GENERATE"},
]


def _output_schema(extra: dict[str, Any]) -> dict[str, Any]:
    properties = {**COMMON_PROPERTIES, **extra}
    required = [*COMMON_REQUIRED, *extra.keys()]
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


def _insert_skill(
    bind: sa.Connection,
    *,
    key: str,
    name: str,
    description: str,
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
                 ARRAY['content.read']::text[], CAST(:model_policy AS jsonb),
                 CAST(:budget AS jsonb))
            """
        ),
        {
            "skill_id": skill_id,
            "definition": json.dumps(definition, ensure_ascii=False),
            "input_schema": json.dumps(INPUT_SCHEMA, ensure_ascii=False),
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


def upgrade() -> None:
    bind = op.get_bind()

    # Existing Skill versions are immutable. Body maxLength therefore lands in
    # variant.post v2; v1 remains available for historical skill_runs.
    post_v2_schema = _output_schema({})
    post_v2_definition = {
        "key": "variant.post",
        "version": 2,
        "steps": TOOL_STEPS,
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
                (:skill_id, 2, CAST(:definition AS jsonb), CAST(:input_schema AS jsonb),
                 CAST(:output_schema AS jsonb), CAST(:prompt_fragments AS jsonb),
                 ARRAY['content.read']::text[], CAST(:model_policy AS jsonb),
                 CAST(:budget AS jsonb))
            """
        ),
        {
            "skill_id": post_id,
            "definition": json.dumps(post_v2_definition, ensure_ascii=False),
            "input_schema": json.dumps(INPUT_SCHEMA, ensure_ascii=False),
            "output_schema": json.dumps(post_v2_schema, ensure_ascii=False),
            "prompt_fragments": json.dumps(
                {
                    "generate": (
                        "Rewrite the source into a platform-native post. Use only facts "
                        "present in PREVIOUS_STEP_OUTPUT.body. Keep body within 300 "
                        "characters (hard cap 320). Every facts_used.quote must be an "
                        "exact quote from the source body. Do not invent facts."
                    )
                },
                ensure_ascii=False,
            ),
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
            "UPDATE skills SET current_version = 2, updated_at = now() "
            "WHERE workspace_id IS NULL AND key = 'variant.post'"
        )
    )

    note_schema = _output_schema(
        {
            "items": {
                "type": "array",
                "minItems": 3,
                "maxItems": 6,
                "items": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "minLength": 1, "maxLength": 80},
                        "quote": {"type": "string", "minLength": 1},
                    },
                    "required": ["text", "quote"],
                    "additionalProperties": False,
                },
            }
        }
    )
    note_definition = {
        "key": "variant.note",
        "version": 1,
        "steps": TOOL_STEPS,
        "guards": ["no_new_facts", "inherit_evidence", "target_length"],
        "stub_shape": {
            "title": "str",
            "body": "str",
            "facts_used": [{"claim": "str", "quote": "str"}],
            "self_check": {"within_length": "bool", "no_new_facts": "bool"},
            "platform_fields": {"cta": "str"},
            "items": [{"text": "str", "quote": "str"}],
        },
        "routing": {
            "genre": "NOTE",
            "channel": "GENERIC",
            "objective": "REPURPOSE",
            "evidence_policy": "ASSET_ONLY",
            "language": "zh",
            "input_shape": "SINGLE_ASSET",
            "risk": "LOW",
            "quality_profile": "SHORT_FORM",
        },
    }
    _insert_skill(
        bind,
        key="variant.note",
        name="Platform Note Variant",
        description="Turn a long-form asset into a 3-6 item note with a quote for every item.",
        output_schema=note_schema,
        prompt=(
            "Turn the source into a compact note. Return 3-6 items; every item has "
            "text (<=80 chars) and an exact source quote. Keep body <=320 chars. "
            "Use only facts present in PREVIOUS_STEP_OUTPUT.body."
        ),
        definition=note_definition,
    )

    script_schema = _output_schema(
        {
            "scenes": {
                "type": "array",
                "minItems": 4,
                "maxItems": 8,
                "items": {
                    "type": "object",
                    "properties": {
                        "shot": {"type": "string", "minLength": 1},
                        "line": {"type": "string", "minLength": 1},
                        "seconds": {"type": "number", "minimum": 3, "maximum": 30},
                    },
                    "required": ["shot", "line", "seconds"],
                    "additionalProperties": False,
                },
            },
            "total_seconds": {"type": "number", "minimum": 60, "maximum": 120},
        }
    )
    script_definition = {
        "key": "variant.script",
        "version": 1,
        "steps": TOOL_STEPS,
        "guards": ["no_new_facts", "inherit_evidence", "target_length"],
        "stub_shape": {
            "title": "str",
            "body": "str",
            "facts_used": [{"claim": "str", "quote": "str"}],
            "self_check": {"within_length": "bool", "no_new_facts": "bool"},
            "platform_fields": {"cta": "str"},
            "scenes": [{"shot": "str", "line": "str", "seconds": "float"}],
            "total_seconds": "float",
        },
        "routing": {
            "genre": "SCRIPT",
            "channel": "GENERIC",
            "objective": "REPURPOSE",
            "evidence_policy": "ASSET_ONLY",
            "language": "zh",
            "input_shape": "SINGLE_ASSET",
            "risk": "LOW",
            "quality_profile": "SHORT_FORM",
        },
    }
    _insert_skill(
        bind,
        key="variant.script",
        name="Short Video Script Variant",
        description="Turn a long-form asset into a 4-8 scene short-video script.",
        output_schema=script_schema,
        prompt=(
            "Turn the source into a 4-8 scene short-video script. Each scene has a "
            "shot, spoken line and seconds; total_seconds must be 60-120. Every "
            "facts_used quote must be exact source text. Do not invent facts."
        ),
        definition=script_definition,
    )

    summary_schema = _output_schema(
        {
            "bullets": {
                "type": "array",
                "minItems": 3,
                "maxItems": 5,
                "items": {"type": "string", "minLength": 1, "maxLength": 120},
            }
        }
    )
    summary_definition = {
        "key": "variant.summary",
        "version": 1,
        "steps": TOOL_STEPS,
        "guards": ["no_new_facts", "inherit_evidence", "target_length"],
        "stub_shape": {
            "title": "str",
            "body": "str",
            "facts_used": [{"claim": "str", "quote": "str"}],
            "self_check": {"within_length": "bool", "no_new_facts": "bool"},
            "platform_fields": {"cta": "str"},
            "bullets": ["str"],
        },
        "routing": {
            "genre": "SUMMARY",
            "channel": "GENERIC",
            "objective": "REPURPOSE",
            "evidence_policy": "ASSET_ONLY",
            "language": "zh",
            "input_shape": "SINGLE_ASSET",
            "risk": "LOW",
            "quality_profile": "SHORT_FORM",
        },
    }
    _insert_skill(
        bind,
        key="variant.summary",
        name="Asset Summary Variant",
        description="Turn a long-form asset into a 3-5 bullet summary capped at 220 chars.",
        output_schema=summary_schema,
        prompt=(
            "Summarize the source into 3-5 bullets. Keep body <=220 chars and use "
            "only facts present in PREVIOUS_STEP_OUTPUT.body; every facts_used quote "
            "must be exact source text."
        ),
        definition=summary_definition,
    )

    # Summary has a tighter body cap than the shared variant default.
    bind.execute(
        sa.text(
            """
            UPDATE skill_versions
               SET output_schema = jsonb_set(
                   output_schema, '{properties,body,maxLength}', '220'::jsonb
               )
             WHERE skill_id = (
                 SELECT id FROM skills
                  WHERE workspace_id IS NULL AND key = 'variant.summary'
             )
               AND version = 1
            """
        )
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM skills WHERE workspace_id IS NULL "
        "AND key IN ('variant.note','variant.script','variant.summary')"
    )
    op.execute(
        "DELETE FROM skill_versions WHERE skill_id = "
        "(SELECT id FROM skills WHERE workspace_id IS NULL AND key = 'variant.post') "
        "AND version = 2"
    )
    op.execute(
        "UPDATE skills SET current_version = 1, updated_at = now() "
        "WHERE workspace_id IS NULL AND key = 'variant.post'"
    )
