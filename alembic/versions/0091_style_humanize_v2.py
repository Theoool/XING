"""style.humanize v2：先拆骨架再重写，并给模型一份必须清零的扫描名单。

## 为什么要升版本

v1 的指令把「只修改确实空泛、模板化或机械的表达，通顺且准确的句子可以原样保留」
写成了主基调。真实跑下来（2026-12-17 的两篇成稿），模型只做了同义词级微调：
`首先/其次/最后` 删了词，`结语` 和升华式结尾几乎原样保留，段落骨架、小标题、
「不是…而是…」「这意味着…」都还在——用户反馈「用过之后 AI 感依然很充足」。

## v2 改了什么

1. **先 plan 后重写**：output_schema 增加 `plan` 字段，要求模型先用它逐段写下原文每段
   的意思（自己的话），再「合上原文」按 plan 重写 body。复制原句的引力因此小得多。
2. **把「重写」说清楚**：禁止保留原句（连续 12 字以上相同即算照抄，专名、数字、引用
   除外）；小标题也要改写；删掉「结语/总结/写在最后」和升华结尾；句长段长要明显不均。
3. **扫描结果当必须清零的名单**：`slop_scan.hits` 里每个模式在改写稿里要清零，
   score 要降到 11 以下（LOW）。eval 里同时更新了扫描规则（见 `xing.style.slop`）。
4. 温度从 0.45 提到 0.75：低温下 flash 模型更倾向照抄原句。

旧 v1 版本保留（历史 skill_runs 仍可追溯），`skills.current_version` 指向 2。
"""

from __future__ import annotations

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0091_style_humanize_v2"
down_revision: str | None = "0090_rss_workspace_sharing"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: 与 0083 相同：输入只多不少会让历史调用方不兼容，这里保持原样。
INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "source_asset_id": {"type": "string", "minLength": 1},
        "instruction": {"type": "string", "minLength": 1, "maxLength": 1000},
    },
    "required": ["source_asset_id"],
    "additionalProperties": False,
}

#: 输出在 v1 基础上增加 plan（模型自己的逐段提纲，不落库）。其余字段与约束不变。
OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "minLength": 1, "maxLength": 300},
        "body": {"type": "string", "minLength": 1, "maxLength": 30000},
        "plan": {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": 30,
        },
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
    "required": ["title", "body", "plan", "changed", "changes", "self_check"],
    "additionalProperties": False,
}

PROMPT = "\n".join(
    [
        (
            "任务：把 PREVIOUS_STEP_OUTPUT.body 这篇稿"
            "子用你自己的话重写一遍。不是润色，不是只换几个词，不要保留原句。"
        ),
        "",
        (
            "分两步做："
        ),
        (
            "第一步，在 plan 里逐段写下原文每一段的意思（每段一条，用自己的"
            "话，不超过 40 字）。这是给你自己看的提纲，不是正文。"
        ),
        (
            "第二步，合上原文，只按 plan 把全文重新写成 body：每一段都"
            "换说法、换语序、换主语、拆句或合句；除专有名词、数字、引文以外，bo"
            "dy 里不能有连续 12 个字以上和原文相同的片段。"
        ),
        "",
        (
            "【改写要求】"
        ),
        (
            "1. 删掉模板连接词：首先/其次/最后/再次、综上所述/总而言之/由"
            "此可见、值得注意的是/需要指出的是/不难发现、换句话说/简单来说/这"
            "意味着/这说明、值得一提的是。删词以后如果前后接不上，就改写成真实的"
            "因果或转折，不要换个连接词继续套。"
        ),
        (
            "2. 拆掉机械句式：不是 A 而是 B、并非 A 而是 B、与其说…"
            "不如说…、不仅…更是…、不仅…还…、既是…也是…、真正的 X 是 Y"
            "、本质上就是。改成平实的直接陈述。"
        ),
        (
            "3. 拆掉对称骨架：不要每节一样长，不要第一/第二/第三的并列清单，"
            "不要通篇「总—分—总」。原文的小标题要改写或合并，不要原样照搬；原文"
            "有 Markdown 小标题时，改写后仍保留小标题层级，不要全删。"
        ),
        (
            "4. 删掉结尾的「结语/总结/写在最后」小节和升华句（愿…、未来可期"
            "、才是对…最好的…、这才是真正的…）。最后一段落在事实、判断或具体动"
            "作上。"
        ),
        (
            "5. 开头不要从大道理或大背景写起，从原文里最具体的事、数字或场景切"
            "入（不许新编）。"
        ),
        (
            "6. 句子长短要明显不均：可以有五六个字的短句，也可以有四五十字的长"
            "句；段落长短也要不均。"
        ),
        (
            "7. 标题如果像模板（「3步…」「5个方法…」「三件必须做的事」），"
            "改成平实、具体的说法。"
        ),
        "",
        (
            "【必须保留】"
        ),
        (
            "- 全部事实、数字、日期、人名、机构名、引用编号、条件、范围、归因词"
            "、不确定性词、立场和链接。不得新增任何事实、数据、引例、人物或结论。"
        ),
        (
            "- Markdown 标题层级、代码块、URL、专有名词。"
        ),
        (
            "- 作者的第一人称和判断力度，不要改成中立报告腔。"
        ),
        (
            "- 如果 INPUT.instruction 有额外要求，在不违反上"
            "面两条的前提下遵守。"
        ),
        "",
        (
            "【对照示例：只学改法，不要照抄内容】"
        ),
        (
            "原文：首先，做好时间管理很重要。其次，要建立反馈机制。最后，要坚持复"
            "盘。这不仅是个人成长的路径，更是通往成功的捷径。未来可期，让我们一起"
            "加油。"
        ),
        (
            "改写：时间到底花在哪儿，过一阵翻一眼记录就清楚。别人给的意见，别只点"
            "头，记下来，隔几天再看。复盘也一样，做完就写两笔。这些事都做了，未必"
            "就能成功，但至少不会原地打转。"
        ),
        "",
        (
            "【程序扫描】"
        ),
        (
            "PREVIOUS_STEP_OUTPUT.slop_scan.hit"
            "s 是程序检测到的 AI 腔模式（examples 是命中的原句），"
            "score 越高越重。改写后的正文里，hits 里每个 patter"
            "n 的命中次数都必须是 0（examples 点名的句子要彻底重写，"
            "不是删个词；专有名词、数字和引文里的原话除外），score 要降到 "
            "11 以下（LOW）。"
        ),
        (
            "交稿前自己复查一遍：hits 还没清空就继续改，不要交卷。如果 IN"
            "PUT.instruction 里带了复查反馈，就是上一轮没有改到位"
            "，这一轮必须逐段重写，不能只改几个词。"
        ),
        "",
        (
            "不要故意加错别字、病句、口水话或虚构经历，也不要为了「像人」牺牲原意"
            "。"
        ),
        "",
        (
            "输出：plan（字符串数组）、title、body、changed、"
            "changes（最多 8 条，只列相对原稿的真实改动；没改就 cha"
            "nged=false 且 changes=[]）、self_chec"
            "k。只输出符合 OUTPUT_SCHEMA 的 JSON。"
        ),
    ]
)

DEFINITION = {
    "key": "style.humanize",
    "version": 2,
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
        "plan": ["str"],
        "changed": "bool",
        "changes": ["str"],
        "self_check": {
            "facts_preserved": "bool",
            "no_new_facts": "bool",
            "naturalized": "bool",
        },
    },
}


def upgrade() -> None:
    bind = op.get_bind()
    skill_id = bind.execute(
        sa.text(
            "SELECT id FROM skills WHERE workspace_id IS NULL AND key = 'style.humanize'"
        )
    ).scalar_one_or_none()
    if skill_id is None:
        # 0083 会在任何全新的库上先跑；拿不到只能说明有人在迁移里手动删过这条
        # built-in，交给后面 `UPDATE ... WHERE key` 的语义静默跳过，不硬造数据。
        return

    bind.execute(
        sa.text(
            """
            INSERT INTO skill_versions
                (skill_id, version, definition, input_schema, output_schema,
                 prompt_fragments, tool_allowlist, model_policy, budget)
            VALUES
                (:skill_id, 2, CAST(:definition AS jsonb), CAST(:input_schema AS jsonb),
                 CAST(:output_schema AS jsonb), CAST(:prompt_fragments AS jsonb),
                 ARRAY['content.read', 'style.slop_scan']::text[], CAST(:model_policy AS jsonb),
                 CAST(:budget AS jsonb))
            ON CONFLICT (skill_id, version) DO NOTHING
            """
        ),
        {
            "skill_id": skill_id,
            "definition": json.dumps(DEFINITION, ensure_ascii=False),
            "input_schema": json.dumps(INPUT_SCHEMA, ensure_ascii=False),
            "output_schema": json.dumps(OUTPUT_SCHEMA, ensure_ascii=False),
            "prompt_fragments": json.dumps({"generate": PROMPT}, ensure_ascii=False),
            "model_policy": json.dumps(
                {"purpose": "GENERATE", "temperature": 0.75}, ensure_ascii=False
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
    bind.execute(
        sa.text(
            "UPDATE skills SET current_version = 2 "
            "WHERE workspace_id IS NULL AND key = 'style.humanize'"
        )
    )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "UPDATE skills SET current_version = 1 "
            "WHERE workspace_id IS NULL AND key = 'style.humanize'"
        )
    )
    bind.execute(
        sa.text(
            "DELETE FROM skill_versions sv USING skills s "
            "WHERE sv.skill_id = s.id AND s.workspace_id IS NULL "
            "AND s.key = 'style.humanize' AND sv.version = 2"
        )
    )
