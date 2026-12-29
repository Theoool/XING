"""澄清 ip.profile 配方：字段语义 + 字段文本与证据分开输出。

旧提示词写的是「Every textual field must cite at least two exact quotes」，
模型容易理解成把每个字段写成 ``{value, evidence}`` 嵌套对象。配合可空联合
类型修复后，schema 会拒绝这种形状，模型又过度保守地把文本字段留空，还会
把 ``headline`` 当成文章标题。这里做两件事：

1. 改写提示词：文本字段就是字符串（或 null），引文统一放在顶层 ``evidence``
   的同名字段下，并说明这些字段是综合概括、引文只需支撑而非逐字复述；
2. 给输出 schema 的每个字段补 ``description``：给结构化生成提供字段语义，
   不再依赖模型猜 ``bio`` / ``headline`` 指什么。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0119_ip_profile_prompt"
down_revision: str | None = "0118_dialogue_content_type"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD = (
    "Read the supplied source assets and derive the creator's editable IP profile. "
    "Every textual field must cite at least two exact quotes from the sources; use the "
    "same asset_id and a verbatim quote from PREVIOUS_STEP_OUTPUT.sources. Never invent "
    "a quote or a fact. If a field cannot be supported, leave it null and return an empty "
    "evidence array for it. voice should describe tone, rhythm, first-person tendency and "
    "preferred/banned expressions. Return only the JSON object."
)
_NEW = (
    "Read the supplied source assets and derive the creator's editable IP profile. "
    "Write each of headline, bio, domain, positioning, differentiation, target_audience, "
    "audience_pain, and business_goal as a plain string (or null), and voice as a flat "
    "object. Field meanings are given in the output schema descriptions. Do not wrap a "
    "field's text and quotes together. These fields are synthesized summaries, not "
    "verbatim quotes: each non-null field must have at least two exact quotes in the "
    "top-level evidence map under the same field name, each item shaped as "
    "{asset_id, quote, note}, using the same asset_id and a verbatim quote from "
    "PREVIOUS_STEP_OUTPUT.sources. The quotes only need to support or illustrate the "
    "field, they do not have to literally state it. Never invent a quote or a fact. Fill "
    "every field that the assets support (including bio) with two supporting quotes; only "
    "set a field to null when the assets are genuinely silent about it, and then leave its "
    "evidence array empty. Return only the JSON object."
)
_DESCRIPTIONS = {
    "display_name": "创作者或账号名称",
    "headline": "创作者的一句话身份标签，不是文章标题",
    "bio": "完整个人简介：概括创作者是谁、做什么内容、风格如何",
    "domain": "主要创作领域",
    "positioning": "核心定位：为哪类读者提供什么独特价值",
    "differentiation": "与同类创作者相比的差异点",
    "target_audience": "核心目标读者群体",
    "audience_pain": "目标读者的核心痛点或焦虑",
    "business_goal": "商业目标或变现方式",
    "voice": (
        "表达风格：tone、rhythm、first_person_tendency、"
        "preferred_expressions、banned_expressions"
    ),
}


def _profile_version(bind: sa.Connection) -> Any:
    return bind.execute(
        sa.text(
            "SELECT rv.id, rv.output_schema "
            "FROM recipe_versions rv JOIN recipes r ON r.id = rv.recipe_id "
            "WHERE r.key = 'ip.profile' "
            "ORDER BY rv.version DESC LIMIT 1"
        )
    ).first()


def upgrade() -> None:
    bind = op.get_bind()
    row = _profile_version(bind)
    if row is None:
        return
    schema: dict[str, Any] = dict(row.output_schema or {})
    properties = dict(schema.get("properties") or {})
    for key, description in _DESCRIPTIONS.items():
        if key in properties:
            properties[key] = {**properties[key], "description": description}
    schema["properties"] = properties
    bind.execute(
        sa.text(
            "UPDATE recipe_versions "
            "SET output_schema = CAST(:schema AS jsonb), "
            "    prompt_fragments = jsonb_set(prompt_fragments, '{generate}', "
            "        to_jsonb(CAST(:prompt AS text))) "
            "WHERE id = :id"
        ),
        {
            "schema": json.dumps(schema, ensure_ascii=False),
            "prompt": _NEW,
            "id": row.id,
        },
    )


def downgrade() -> None:
    bind = op.get_bind()
    row = _profile_version(bind)
    if row is None:
        return
    schema: dict[str, Any] = dict(row.output_schema or {})
    properties = dict(schema.get("properties") or {})
    for key in _DESCRIPTIONS:
        if key in properties:
            properties[key] = {k: v for k, v in properties[key].items() if k != "description"}
    schema["properties"] = properties
    bind.execute(
        sa.text(
            "UPDATE recipe_versions "
            "SET output_schema = CAST(:schema AS jsonb), "
            "    prompt_fragments = jsonb_set(prompt_fragments, '{generate}', "
            "        to_jsonb(CAST(:prompt AS text))) "
            "WHERE id = :id"
        ),
        {
            "schema": json.dumps(schema, ensure_ascii=False),
            "prompt": _OLD,
            "id": row.id,
        },
    )
