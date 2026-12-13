"""选题 → 创作台 → 写作 的交接板。

这条链上曾经有两个「重新开始」：创作台挖信号时不读选题的 thesis/angle，
写作时不读战略。两处都表现为「明明选了题，写出来却是另一篇」。

这个模块只做一件事：把「已经定下的判断」和「这个号的写作纪律」拼成
提示词块，让 signals / ideas / writer 三处读同一份事实，而不是各自猜。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy import select

from xing.creative import diversity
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
    """把战略配置压成一段给模型看的写作纪律。支持两种配置形状：

    1. 完整版（voice/rhythm/titles/audience/pillars）；
    2. 旧的 ``strategy_config_for_system`` 精简版（tone/voice_do/...）。

    两种都读，是因为库里同时存在；只认一种会让一半工作区的战略静默失效。
    """
    compact_raw = config.get("strategy_config_for_system")
    compact: dict[str, Any] = compact_raw if isinstance(compact_raw, dict) else {}
    account_raw = config.get("account")
    account: dict[str, Any] = account_raw if isinstance(account_raw, dict) else {}
    audience_raw = config.get("audience")
    audience: dict[str, Any] = audience_raw if isinstance(audience_raw, dict) else {}
    voice_raw = config.get("voice")
    voice: dict[str, Any] = voice_raw if isinstance(voice_raw, dict) else {}
    rhythm_raw = config.get("rhythm")
    rhythm: dict[str, Any] = rhythm_raw if isinstance(rhythm_raw, dict) else {}
    titles_raw = config.get("titles")
    titles: dict[str, Any] = titles_raw if isinstance(titles_raw, dict) else {}
    risks_raw = config.get("risks")
    risks: dict[str, Any] = risks_raw if isinstance(risks_raw, dict) else {}

    lines: list[str] = []

    name = str(account.get("name") or "").strip()
    genre = str(account.get("genre") or "").strip()
    if name or genre:
        lines.append(f"账号：{name}{(' · ' + genre) if genre else ''}")

    positioning = str(config.get("positioning") or compact.get("positioning") or "").strip()
    if positioning:
        lines.append(f"定位：{positioning}")

    audience_bits = [
        str(audience.get("primary") or compact.get("target_audience") or "").strip(),
        str(audience.get("state") or "").strip(),
    ]
    audience_bits = [item for item in audience_bits if item]
    if audience_bits:
        lines.append("读者：" + "；".join(audience_bits))
    allergy = _as_list(audience.get("allergy"))
    if allergy:
        lines.append("读者反感：" + "、".join(allergy))

    tone = str(compact.get("tone") or "").strip()
    if tone:
        lines.append(f"语气：{tone}")
    for key, label in (("syntax", "句法"), ("diction", "用词"), ("stance", "态度")):
        value = str(voice.get(key) or "").strip()
        if value:
            lines.append(f"{label}：{value}")

    voice_rules = dict(voice)
    if not voice_rules.get("do"):
        voice_rules["do"] = _as_list(compact.get("voice_do"))
    must, ending = diversity.normalize_voice_rules(voice_rules)
    if must:
        lines.append("必须：\n" + "\n".join(f"- {item}" for item in must))

    forbid = _as_list(voice.get("dont")) or _as_list(compact.get("voice_dont"))
    if forbid:
        lines.append("禁止：\n" + "\n".join(f"- {item}" for item in forbid))

    if ending:
        lines.append(f"结尾：{ending}")
    length = str(rhythm.get("length") or compact.get("length") or "").strip()
    if length:
        lines.append(f"篇幅：{length}")

    forms = _as_list(titles.get("forms"))
    title_forbid = _as_list(titles.get("forbid"))
    max_chars = titles.get("max_chars")
    title_bits: list[str] = []
    if isinstance(max_chars, int) and max_chars > 0:
        title_bits.append(f"不超过 {max_chars} 字")
    if forms:
        title_bits.append("形式：" + "、".join(forms))
    if title_forbid:
        title_bits.append("禁止：" + "、".join(title_forbid))
    if title_bits:
        lines.append("标题：" + "；".join(title_bits))

    pillars = config.get("pillars")
    if isinstance(pillars, list):
        items = [
            f"- {str(item.get('name') or '').strip()}：{str(item.get('rule') or '').strip()}"
            for item in pillars
            if isinstance(item, dict) and str(item.get("name") or "").strip()
        ]
        if items:
            lines.append("常写的内容线：\n" + "\n".join(items))

    style_risks = _as_list(risks.get("style"))
    if style_risks:
        lines.append("风格风险：" + "；".join(style_risks))

    if not lines:
        return ""
    text = "【这个号的写作纪律】\n" + "\n".join(lines)
    return text[:MAX_BLOCK_CHARS]


def title_rule_of(config: dict[str, Any]) -> TitleRule:
    titles_raw = config.get("titles")
    titles: dict[str, Any] = titles_raw if isinstance(titles_raw, dict) else {}
    compact_raw = config.get("strategy_config_for_system")
    compact: dict[str, Any] = compact_raw if isinstance(compact_raw, dict) else {}
    max_chars = titles.get("max_chars")
    if not isinstance(max_chars, int) or max_chars <= 0:
        max_chars = None
        # 兼容精简版里「标题不超过 12 字」这种自然语言。
        match = re.search(r"标题[^0-9]{0,6}(\d{1,3})\s*字", str(compact.get("length") or ""))
        if match:
            max_chars = int(match.group(1))
    forbid: list[str] = []
    for item in _as_list(titles.get("forbid")):
        # 「感叹号」这类是描述，不是字面量；只取能直接匹配的符号与词。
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
