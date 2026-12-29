"""选题 → 创作台 → 写作 的交接板。

这条链上曾经有两个「重新开始」：创作台挖信号时不读选题的 thesis/angle，
写作时不读战略。两处都表现为「明明选了题，写出来却是另一篇」。

这个模块只做一件事：把「已经定下的判断」和「这个号的写作纪律」拼成
提示词块，让 signals / ideas / writer 三处读同一份事实，而不是各自猜。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy import select

from xing.creative import diversity
from xing.creative.strategy_config import strategy_contract
from xing.db.worker import WorkerSession
from xing.models.strategy import Strategy, StrategyStatus, StrategyVersion
from xing.models.topic import Topic

#: 提示词块的字符上限。交接板是约束，不是资料库：超长的战略摘抄会把
#: 真正的材料挤出上下文，模型反而更容易跑题。
MAX_BLOCK_CHARS = 2400


@dataclass(frozen=True, slots=True)
class TitleRule:
    max_chars: int | None = None
    #: 禁止出现在标题里的字符串（「？」「干货」…）。空表示没有规则。
    forbid: tuple[str, ...] = ()

    def accepts(self, title: str) -> bool:
        text = title.strip()
        if not text:
            return False
        # 长度按去空白后的字符数算，与用户数标题的方式一致。
        if self.max_chars is not None and len("".join(text.split())) > self.max_chars:
            return False
        return all(item not in text for item in self.forbid)


@dataclass(frozen=True, slots=True)
class Handoff:
    topic_id: UUID | None
    title: str = ""
    thesis: str = ""
    angle: str = ""
    why_now: str = ""
    audience: str = ""
    outline: tuple[str, ...] = ()
    counterpoints: tuple[str, ...] = ()
    strategy_text: str = ""
    title_rule: TitleRule = field(default_factory=TitleRule)


def _as_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def render_strategy(config: dict[str, Any]) -> str:
    """把战略配置压成一段给模型看的写作纪律。

    兼容完整版、``strategy_config_for_system`` 精简版和桌面端扁平版。所有形状先
    归一到 :mod:`xing.creative.strategy_config`，避免某个入口保存的战略在写作时静默失效。
    """
    contract = strategy_contract(config)
    lines: list[str] = []

    if contract.account_name or contract.account_genre:
        account = contract.account_name
        if contract.account_genre:
            account += (" · " + contract.account_genre) if account else contract.account_genre
        lines.append(f"账号：{account}")

    if contract.positioning:
        lines.append(f"定位：{contract.positioning}")
    if contract.promise and contract.promise not in contract.positioning:
        lines.append(f"承诺：{contract.promise}")

    audience_bits = [item for item in (contract.audience_primary, contract.audience_state) if item]
    if audience_bits:
        lines.append("读者：" + "；".join(audience_bits))
    if contract.audience_allergy:
        lines.append("读者反感：" + "、".join(contract.audience_allergy))

    # 顺序是有意的：内容线、标题禁令、底线放前面 —— 它们决定「写什么、不写什么」，
    # 一旦被预算截断，被砍掉的应该是后面的语气形容，而不是这些硬约束。
    pillar_lines = [
        f"- {pillar.name}：{pillar.rule}" if pillar.rule else f"- {pillar.name}"
        for pillar in contract.pillars
    ]
    if pillar_lines:
        lines.append("常写的内容线：\n" + "\n".join(pillar_lines))

    title_bits: list[str] = []
    if contract.titles_max_chars:
        title_bits.append(f"不超过 {contract.titles_max_chars} 字")
    if contract.titles_forms:
        title_bits.append("形式：" + "、".join(contract.titles_forms))
    if contract.titles_forbid:
        title_bits.append("禁止：" + "、".join(contract.titles_forbid))
    if title_bits:
        lines.append("标题：" + "；".join(title_bits))

    if contract.risk_content:
        lines.append("底线：\n" + "\n".join(f"- {item}" for item in contract.risk_content))

    if contract.tone:
        lines.append(f"语气：{contract.tone}")
    for label, value in (
        ("句法", contract.syntax),
        ("用词", contract.diction),
        ("态度", contract.stance),
        ("幽默", contract.humor),
    ):
        if value:
            lines.append(f"{label}：{value}")

    voice_rules = {"do": list(contract.voice_do), "ending": contract.ending}
    must, ending = diversity.normalize_voice_rules(voice_rules)
    if must:
        lines.append("必须：\n" + "\n".join(f"- {item}" for item in must))
    if contract.voice_dont:
        lines.append("禁止：\n" + "\n".join(f"- {item}" for item in contract.voice_dont))
    if ending:
        lines.append(f"结尾：{ending}")

    if contract.length:
        lines.append(f"篇幅：{contract.length}")
    if contract.cadence:
        lines.append(f"更新节奏：{contract.cadence}")

    if contract.risk_style:
        lines.append("风格风险：" + "；".join(contract.risk_style))

    if not lines:
        return ""
    text = "【这个号的写作纪律】\n" + "\n".join(lines)
    return text[:MAX_BLOCK_CHARS]


def title_rule_of(config: dict[str, Any]) -> TitleRule:
    contract = strategy_contract(config)
    max_chars = contract.titles_max_chars
    forbid: list[str] = []
    for item in contract.titles_forbid:
        if item == "感叹号":
            forbid.append("！")
        elif item == "问号":
            forbid.append("？")
        elif len(item) <= 6:
            forbid.append(item)
    forbid.extend(["？", "！"])
    return TitleRule(max_chars=max_chars, forbid=tuple(dict.fromkeys(forbid)))


def render_topic(handoff: Handoff) -> str:
    if not (handoff.thesis or handoff.angle or handoff.outline):
        return ""
    lines = ["【已经定下的选题（不要换题）】"]
    if handoff.title:
        lines.append(f"题目：{handoff.title}")
    if handoff.thesis:
        lines.append(f"核心判断：{handoff.thesis}")
    if handoff.angle:
        lines.append(f"切入角度：{handoff.angle}")
    if handoff.why_now:
        lines.append(f"为什么现在：{handoff.why_now}")
    if handoff.audience:
        lines.append(f"写给谁：{handoff.audience}")
    if handoff.outline:
        lines.append(
            "提纲：\n" + "\n".join(f"{i}. {item}" for i, item in enumerate(handoff.outline, 1))
        )
    if handoff.counterpoints:
        lines.append("必须回应的反例：" + "；".join(handoff.counterpoints))
    return ("\n".join(lines))[:MAX_BLOCK_CHARS]


async def load(workspace_id: UUID, topic_id: UUID | None) -> Handoff:
    """读选题简报与当前生效战略。任何一边缺失都返回空字段，不抛错。"""
    brief: dict[str, Any] = {}
    title = ""
    if topic_id is not None:
        async with WorkerSession() as session:
            topic = await session.get(Topic, topic_id)
            if topic is not None and topic.workspace_id == workspace_id:
                title = topic.title or ""
                brief = dict(topic.brief or {})

    config = await _active_strategy(workspace_id)
    return Handoff(
        topic_id=topic_id,
        title=title,
        thesis=str(brief.get("thesis") or "").strip(),
        angle=str(brief.get("angle") or "").strip(),
        why_now=str(brief.get("why_now") or "").strip(),
        audience=str(brief.get("audience") or "").strip(),
        outline=tuple(_as_list(brief.get("outline"))),
        counterpoints=tuple(_as_list(brief.get("counterpoints"))),
        strategy_text=render_strategy(config),
        title_rule=title_rule_of(config),
    )


async def load_strategy_text(workspace_id: UUID) -> str:
    """写作上下文只取这一句：战略渲染成文本。读不到就返回空串。"""
    return render_strategy(await _active_strategy(workspace_id))


async def _active_strategy(workspace_id: UUID) -> dict[str, Any]:
    async with WorkerSession() as session:
        row = (
            await session.execute(
                select(StrategyVersion.strategy_config)
                .join(Strategy, Strategy.id == StrategyVersion.strategy_id)
                .where(
                    Strategy.workspace_id == workspace_id,
                    Strategy.status == StrategyStatus.ACTIVE,
                    StrategyVersion.version_number == Strategy.current_version_number,
                )
                .limit(1)
            )
        ).first()
    return dict(row[0] or {}) if row is not None else {}


__all__ = [
    "Handoff",
    "MAX_BLOCK_CHARS",
    "TitleRule",
    "load",
    "load_strategy_text",
    "render_strategy",
    "render_topic",
    "title_rule_of",
]
