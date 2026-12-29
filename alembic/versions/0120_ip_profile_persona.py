"""画像反推产出「人设」：``voice.persona`` / ``voice.pov`` + 与素材同语言输出。

旧 prompt 用英文写、没有规定输出语言，中文账号反推出来的
headline/positioning 是英文第三人称招商体，``bio`` 经常为 null；
``voice`` 只有 tone 等形容词，没有「我是谁、用什么人称对谁说话」。
正文 prompt 现在只认这一段当人设，因此画像侧必须把它产出来。

同时把 ``voice`` 在 output_schema 里从自由对象收紧成带字段说明的固定形状，
结构化输出才会真的产出 persona / pov / habits / banned。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0120_ip_profile_persona"
down_revision: str | None = "0119_ip_profile_prompt"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_PROMPT = (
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

_OLD_VOICE_DESCRIPTION = (
    "表达风格：tone、rhythm、first_person_tendency、preferred_expressions、banned_expressions"
)

_NEW_PROMPT = (
    "Read the supplied source assets and derive the creator's editable IP profile. "
    "Write every text field in the SAME language as the source assets: Chinese assets "
    "-> Chinese output, never English marketing copy. Write each of headline, bio, "
    "domain, positioning, differentiation, target_audience, audience_pain, and "
    "business_goal as a plain string (or null). Field meanings are given in the output "
    "schema descriptions. Do not wrap a field's text and quotes together.\n\n"
    "The voice object is the narrator persona used when the creator writes. It MUST "
    "contain: persona (2-4 first-person sentences answering who I am as the narrator, "
    "starting with 我是…, written from inside the creator's own voice, including the "
    "identity/credential they speak from, their stance with the audience, how they "
    "refer to themselves and how they address the audience — NOT a third-person "
    "marketing bio like 该创作者… or This creator…); pov (one sentence fixing narrative "
    "point of view and forms of address, e.g. 第一人称「我」对镜头说话，称观众「你」「咱们」；"
    "不用「本文」「读者」，不第三人称转述自己); tone (one sentence); habits (3-6 "
    "concrete, checkable writing moves observed in the assets: opening move, analogy, "
    "catchphrase, transition, closing move); banned (expressions or tones that would "
    "break the persona; empty array if none observed).\n\n"
    "These fields are synthesized summaries, not verbatim quotes: each non-null field "
    "must have at least two exact quotes in the top-level evidence map under the same "
    "field name, each item shaped as {asset_id, quote, note}, using the same asset_id "
    "and a verbatim quote from PREVIOUS_STEP_OUTPUT.sources. The quotes only need to "
    "support or illustrate the field, they do not have to literally state it. Never "
    "invent a quote or a fact. Fill every field that the assets support — bio included "
    "— with two supporting quotes; only set a field to null when the assets are "
    "genuinely silent about it, and then leave its evidence array empty. Return only "
    "the JSON object."
)

_NEW_VOICE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "description": "叙述者人设与表达风格，全部用素材同语言（中文素材写中文）",
    "properties": {
        "persona": {
            "type": "string",
            "description": (
                "第一人称「我是谁」：2–4 句，以「我是…」开头；身份/资历、立场、"
                "对谁说话、自称、怎么称呼读者。不是第三人称招商简介。"
            ),
        },
        "pov": {
            "type": "string",
            "description": (
                "叙述视角与称呼，一句话：第一人称/第二人称、自称与对读者的称呼，"
                "以及明确不用的第三人称说法（本文/读者/第三人称转述自己）"
            ),
        },
        "tone": {"type": "string", "description": "语气，一句话"},
        "habits": {
            "type": "array",
            "items": {"type": "string"},
            "description": "3–6 条从原文观察到的具体写法：开场动作、比喻、口头禅、转折、收尾",
        },
        "banned": {
            "type": "array",
            "items": {"type": "string"},
            "description": "与作者口吻冲突的表达或腔调（禁用词/禁用句式），没有就空数组",
        },
    },
    "required": ["persona", "pov", "tone", "habits", "banned"],
    "additionalProperties": False,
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
    properties["voice"] = json.loads(json.dumps(_NEW_VOICE_SCHEMA))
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
            "prompt": _NEW_PROMPT,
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
    properties["voice"] = {"type": "object", "description": _OLD_VOICE_DESCRIPTION}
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
            "prompt": _OLD_PROMPT,
            "id": row.id,
        },
    )
