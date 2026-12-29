"""重写 ip.profile 反推提示词：中文、先读后写、字段分离、证据可空。

旧提示词（0120）仍然有两个问题：
1. 要求每个字段「至少两条逐字引文」，而 positioning / audience_pain /
   business_goal 这类综合判断在单篇素材里往往找不到可直接引用的原句，
   模型于是要么编造引文被后置校验丢掉，要么把字段留 null；
2. voice 只要求 2–4 句人设 + 几条 habits，没有说明 habits 必须来自原文
   观察、也没有给 banned 的判定口径，产出的规则多为「专业、有温度」这类
   无法执行的评价词，风格档案和写作 prompt 都拿不到有效信息。

新版把提示词改成中文，明确「先通读再下判断」，把证据要求从「每字段至少两条」
放宽为「尽量 1–2 条、找不到可为空、绝不编造」，并把 voice 拆成
persona / pov / tone / habits / banned 的逐项写法与反例。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0121_ip_profile_style_v2"
down_revision: str | None = "0120_ip_profile_persona"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_PROMPT = (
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

_NEW_PROMPT = (
    "你是中文内容平台的资深 IP 策划。请根据 PREVIOUS_STEP_OUTPUT.sources 里的全部原文素材"
    "（含标题、正文与原子条目），反推这个账号的 IP 画像与叙述者人设。"
    "输出语言必须与素材一致：中文素材写中文，不要写英文招商体。\n\n"
    "## 先通读，再下判断\n"
    "先读完全部素材，回答三个问题：他长期在写什么；他以什么身份、对谁说话；"
    "他写作时有哪些稳定、可复现的动作。只依据素材中反复出现或明确可判断的东西。"
    "不要把单篇的题材、文中的受访者、被批判对象或故事主人公当成作者本人；"
    "不要把文章标题当成 headline 或 display_name。\n\n"
    "## 输出字段（字段含义见 schema 描述）\n"
    "- display_name：账号或栏目名；素材中未出现时，用最能代表该账号的名字，"
    "不要用文章里的当事人或受访者名字。\n"
    "- headline：一句话身份标签，≤40 字，不是文章标题。\n"
    "- bio：80–150 字的第三人称简介：这个账号是谁、写什么、给谁看。素材足够就写，"
    "不要留 null。\n"
    "- domain、positioning、differentiation、target_audience、audience_pain、"
    "business_goal：用平实中文写清楚，不要堆「赋能、闭环、抓手、打造生态」这类招商"
    "黑话；没有依据的商业数字、变现方式不要编。素材确实支持不到的字段才置 null。\n"
    "- voice：只回答「怎么写」，不要重复定位和简介，全部用素材同语言：\n"
    "  * persona：2–3 句第一人称「我是谁」，以「我是…」开头，用作者自己的口吻写"
    "身份/资历、立场、与读者的关系、怎么称呼自己与读者；不是第三人称简介，"
    "不能写成「该创作者…」。\n"
    "  * pov：1 句，固定人称与称呼（例如：第一人称「我」对读者说话，称读者「你」"
    "「你们」；不用「本文」「笔者」「读者」；不第三人称转述自己）。\n"
    "  * tone：1 句，≤40 字，给可验证的语体质感；禁止「专业、有温度、有洞察力、"
    "接地气」这类空评价。\n"
    "  * habits：3–6 条，每条都是从原文直接观察到的写法，写成「怎么做 + 可检查的"
    "标志」：开头第一句怎么起、句子长短与换气、段落长度与换行节奏、怎么转折、"
    "比喻和例子从哪来、怎么收尾、人称与称呼。口头禅必须原样来自素材，不得发明。\n"
    "  * banned：3–10 个会破坏这个口吻的套话、书面词、招商黑话或网络烂梗；"
    "不要列作者自己常用的词。确实没有就给空数组。\n\n"
    "## 证据\n"
    "顶层 evidence 是字段级证据表：每个字段名下放 {asset_id, quote, note} 条目，"
    "quote 必须是素材正文里连续出现的原句（不是改写，也不是标题拼接），"
    "asset_id 用素材里的 id。每个非空字段尽量给 1–2 条最有力的引文支撑；"
    "像 positioning、audience_pain、business_goal 这类综合判断，如果素材里确实"
    "没有可直接引用的原句，该字段的 evidence 数组可以为空 —— 但绝不能编造引文、"
    "数据或经历。display_name 不需要证据。\n\n"
    "只输出 JSON 对象。"
)

_DESCRIPTIONS = {
    "display_name": "创作者或账号名称；不要用文章里的当事人或受访者名字",
    "headline": "一句话身份标签（≤40字），不是文章标题",
    "bio": "80–150 字第三人称简介：账号是谁、写什么、给谁看",
    "domain": "主要创作领域",
    "positioning": "核心定位：为哪类读者提供什么独特价值",
    "differentiation": "与同类创作者相比的差异点",
    "target_audience": "核心目标读者群体",
    "audience_pain": "目标读者的核心痛点或焦虑",
    "business_goal": "商业目标或变现方式（素材没有就留 null，不要编）",
    "voice": "叙述者人设与表达风格：persona、pov、tone、habits、banned",
}

_OLD_DESCRIPTIONS = {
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

_NEW_VOICE_PROPERTIES = {
    "persona": {
        "type": "string",
        "description": (
            "第一人称「我是谁」：2–3 句，以「我是…」开头；身份/资历、立场、对谁说话、"
            "自称与对读者的称呼；不是第三人称招商简介"
        ),
    },
    "pov": {
        "type": "string",
        "description": "叙述视角与称呼，一句话：人称、自称、对读者的称呼，以及不用的第三人称说法",
    },
    "tone": {"type": "string", "description": "语体质感，1 句 ≤40 字，可验证，不写空泛评价词"},
    "habits": {
        "type": "array",
        "items": {"type": "string"},
        "description": (
            "3–6 条从原文观察到的具体写法：开头、句长换气、段落换行、转折、"
            "举例、收尾、口头禅"
        ),
    },
    "banned": {
        "type": "array",
        "items": {"type": "string"},
        "description": "3–10 个破坏作者口吻的套话/书面词/招商黑话；没有就空数组",
    },
}

_OLD_VOICE_PROPERTIES = {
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


def _apply(
    bind: sa.Connection,
    *,
    prompt: str,
    descriptions: dict[str, str],
    voice_properties: dict[str, Any],
) -> None:
    row = _profile_version(bind)
    if row is None:
        return
    schema: dict[str, Any] = dict(row.output_schema or {})
    properties = dict(schema.get("properties") or {})
    for key, description in descriptions.items():
        if key in properties:
            properties[key] = {**properties[key], "description": description}
    if "voice" in properties:
        voice_schema = dict(properties["voice"] or {})
        voice_schema["properties"] = voice_properties
        properties["voice"] = voice_schema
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
            "prompt": prompt,
            "id": row.id,
        },
    )


def upgrade() -> None:
    _apply(
        op.get_bind(),
        prompt=_NEW_PROMPT,
        descriptions=_DESCRIPTIONS,
        voice_properties=_NEW_VOICE_PROPERTIES,
    )


def downgrade() -> None:
    _apply(
        op.get_bind(),
        prompt=_OLD_PROMPT,
        descriptions=_OLD_DESCRIPTIONS,
        voice_properties=_OLD_VOICE_PROPERTIES,
    )
