"""Register the deterministic AI-style scan tool and style.humanize Skill."""

from __future__ import annotations

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0083_style_humanize"
down_revision: str | None = "0082_event_hot_fields"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()

    scan_input_schema = {
        "type": "object",
        "properties": {
            "title": {"type": ["string", "null"]},
            "body": {"type": "string", "minLength": 1},
        },
        "required": ["body"],
        "additionalProperties": True,
    }
    scan_output_schema = {
        "type": "object",
        "properties": {
            "title": {"type": ["string", "null"]},
            "body": {"type": "string"},
            "slop_scan": {
                "type": "object",
                "properties": {
                    "schema": {"type": "string", "const": "slop.v1"},
                    "score": {"type": "integer", "minimum": 0, "maximum": 100},
                    "risk": {"type": "string", "enum": ["LOW", "MEDIUM", "HIGH"]},
                    "char_count": {"type": "integer", "minimum": 0},
                    "metrics": {
                        "type": "object",
                        "properties": {
                            "paragraph_count": {"type": "integer", "minimum": 0},
                            "sentence_count": {"type": "integer", "minimum": 0},
                            "avg_sentence_chars": {"type": "number", "minimum": 0},
                            "sentence_length_std": {"type": "number", "minimum": 0},
                            "short_sentence_ratio": {"type": "number", "minimum": 0, "maximum": 1},
                            "bullet_count": {"type": "integer", "minimum": 0},
                            "bold_count": {"type": "integer", "minimum": 0},
                            "dash_count": {"type": "integer", "minimum": 0},
                            "sequence_count": {"type": "integer", "minimum": 0},
                            "paragraph_length_cv": {"type": "number", "minimum": 0},
                        },
                        "required": [
                            "paragraph_count",
                            "sentence_count",
                            "avg_sentence_chars",
                            "sentence_length_std",
                            "short_sentence_ratio",
                            "bullet_count",
                            "bold_count",
                            "dash_count",
                            "sequence_count",
                            "paragraph_length_cv",
                        ],
                        "additionalProperties": False,
                    },
                    "hits": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "category": {"type": "string"},
                                "pattern": {"type": "string"},
                                "count": {"type": "integer", "minimum": 1},
                                "weight": {"type": "integer", "minimum": 1},
                                "examples": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                    "maxItems": 3,
                                },
                            },
                            "required": ["category", "pattern", "count", "weight", "examples"],
                            "additionalProperties": False,
                        },
                    },
                    "suggestions": {"type": "array", "items": {"type": "string"}},
                },
                "required": [
                    "schema",
                    "score",
                    "risk",
                    "char_count",
                    "metrics",
                    "hits",
                    "suggestions",
                ],
                "additionalProperties": False,
            },
        },
        "required": ["title", "body", "slop_scan"],
        "additionalProperties": False,
    }

    tool_id = bind.execute(
        sa.text(
            """
            INSERT INTO tools
                (workspace_id, key, name, description, kind, side_effect,
                 status, current_version)
            VALUES
                (NULL, 'style.slop_scan', 'Scan AI Style',
                 'Detect template phrases, inflated wording and mechanical rhythm in Chinese text.',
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
                 'xing.tools.style:slop_scan', 10000, '{}'::jsonb)
            """
        ),
        {
            "tool_id": tool_id,
            "input_schema": json.dumps(scan_input_schema, ensure_ascii=False),
            "output_schema": json.dumps(scan_output_schema, ensure_ascii=False),
        },
    )

    humanize_input_schema = {
        "type": "object",
        "properties": {
            "source_asset_id": {"type": "string", "minLength": 1},
            "instruction": {"type": "string", "minLength": 1, "maxLength": 1000},
        },
        "required": ["source_asset_id"],
        "additionalProperties": False,
    }
    humanize_output_schema = {
        "type": "object",
        "properties": {
            "title": {"type": "string", "minLength": 1, "maxLength": 300},
            "body": {"type": "string", "minLength": 1, "maxLength": 30000},
            "changed": {"type": "boolean"},
            "changes": {
                "type": "array",
                "items": {"type": "string"},
                "maxItems": 8,
            },
            "self_check": {
                "type": "object",
                "properties": {
                    "facts_preserved": {"type": "boolean"},
                    "no_new_facts": {"type": "boolean"},
                    "naturalized": {"type": "boolean"},
                },
                "required": ["facts_preserved", "no_new_facts", "naturalized"],
                "additionalProperties": False,
            },
        },
        "required": ["title", "body", "changed", "changes", "self_check"],
        "additionalProperties": False,
    }
    definition = {
        "key": "style.humanize",
        "version": 1,
        "steps": [
            {
                "type": "tool",
                "tool": "content.read",
                "input": {"asset_id": "$input.source_asset_id"},
            },
            {"type": "tool", "tool": "style.slop_scan"},
            {"type": "model", "purpose": "GENERATE"},
        ],
        "guards": ["no_new_facts", "preserve_author_voice", "editorial_only"],
        "routing": {
            "genre": "ARTICLE",
            "channel": "GENERIC",
            "objective": "HUMANIZE",
            "evidence_policy": "SOURCE_ONLY",
            "language": "zh",
            "input_shape": "SINGLE_ASSET",
            "risk": "LOW",
            "quality_profile": "STANDARD",
        },
        "stub_shape": {
            "title": "str",
            "body": "str",
            "changed": "bool",
            "changes": ["str"],
            "self_check": {
                "facts_preserved": "bool",
                "no_new_facts": "bool",
                "naturalized": "bool",
            },
        },
    }
    prompt_fragment = (
        "把 PREVIOUS_STEP_OUTPUT.body 改写成自然、克制、适合直接发表的简体中文。"
        "PREVIOUS_STEP_OUTPUT.slop_scan 只是诊断提示，不是禁词清单："
        "只修改确实空泛、模板化或机械的表达，通顺且准确的句子可以原样保留。"
        "必须保留全部事实、数字、日期、人名、机构名、引用、条件、范围、归因、"
        "不确定性、立场和链接；不得新增案例、数据、引文、人物经历或结论。"
        "保留 Markdown 标题层级、代码、URL、专有名词和作者原本的语气。"
        "优先使用具体名词和动词，允许长短句自然变化；避免空泛铺垫、套话连接词、"
        "机械排比、过度破折号、抽象大词、口号式结尾和无依据的升华。"
        "不要用同义词逐句替换，不要故意加入错别字、病句或虚构口语。"
        "这不是为了绕过 AI 检测器；目标是让文本更准确、更具体、更像作者本人所写。"
        "如果 INPUT.instruction 存在，在不违背以上事实与作者声音约束时遵守它。"
        "changes 只列真实做过的编辑，最多 8 条；没有改动时 changed=false 且 changes=[]。"
        "self_check 逐项如实填写。只输出符合 OUTPUT_SCHEMA 的 JSON。"
    )
    skill_id = bind.execute(
        sa.text(
            """
            INSERT INTO skills
                (workspace_id, key, name, description, status, current_version)
            VALUES
                (NULL, 'style.humanize', 'Humanize Style',
                 'Reduce template-like AI style while preserving facts and author voice.',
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
                 ARRAY['content.read', 'style.slop_scan']::text[], CAST(:model_policy AS jsonb),
                 CAST(:budget AS jsonb))
            """
        ),
        {
            "skill_id": skill_id,
            "definition": json.dumps(definition, ensure_ascii=False),
            "input_schema": json.dumps(humanize_input_schema, ensure_ascii=False),
            "output_schema": json.dumps(humanize_output_schema, ensure_ascii=False),
            "prompt_fragments": json.dumps({"generate": prompt_fragment}, ensure_ascii=False),
            "model_policy": json.dumps(
                {"purpose": "GENERATE", "temperature": 0.45},
                ensure_ascii=False,
            ),
            "budget": json.dumps(
                {
                    "max_cost": "1.2",
                    "max_steps": 4,
                    "max_tokens": 160000,
                    "max_output_tokens": 8000,
                },
                ensure_ascii=False,
            ),
        },
    )


def downgrade() -> None:
    op.execute("DELETE FROM skills WHERE workspace_id IS NULL AND key = 'style.humanize'")
    op.execute("DELETE FROM tools WHERE workspace_id IS NULL AND key = 'style.slop_scan'")