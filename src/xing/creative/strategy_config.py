"""Active-strategy normalization shared by prompts, briefs, matching, and gates.

The database has always accepted an open JSON object. Over time three shapes
appeared in practice:

* full strategy (``account / audience / pillars / voice / rhythm / titles``)
* compact system block (``strategy_config_for_system``)
* flat UI form (``positioning string / content_directions / target_audience``)

Consumers used to read different subsets of those shapes. This module turns all
three into one read model so a strategy saved by any entry point means the same
thing everywhere. It is deliberately pure and dependency-free so API, worker,
and tests can all import it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

_ARROW = re.compile(r"\s*(?:→|⇒|->|=>)\s*")
_DIRECTION_SPLIT = re.compile(r"[，,、\n]+")
_TITLE_LIMIT = re.compile(r"标题[^0-9]{0,6}(\d{1,3})\s*字")


@dataclass(frozen=True, slots=True)
class StrategyPillar:
    name: str
    rule: str = ""
    share: float = 0.0
    id: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "rule": self.rule,
            "share": self.share,
        }


@dataclass(frozen=True, slots=True)
class StrategyGates:
    """Editorial thresholds derived from ``editorial_gates_target``.

    Defaults no longer require counterpoints (``require_counterpoints=False``).
    Once a strategy declares an explicit target, the target wins -- including
    its relaxed essay settings.
    """

    configured: bool = False
    require_thesis: bool = True
    min_outline_sections: int = 3
    require_evidence: bool = True
    require_counterpoints: bool = False
    min_bandwidth: float = 0.08
    require_anchors_for_factual_claims: bool = False


@dataclass(frozen=True, slots=True)
class StrategyContract:
    account_name: str
    account_genre: str

    positioning: str
    promise: str
    metaphor: str
    differentiation: tuple[str, ...]
    non_goals: tuple[str, ...]
    reader_takeaway: str

    audience_primary: str
    audience_short: str
    audience_state: str
    audience_allergy: tuple[str, ...]

    pillars: tuple[StrategyPillar, ...]
    content_directions: tuple[str, ...]

    tone: str
    syntax: str
    diction: str
    stance: str
    humor: str
    voice_do: tuple[str, ...]
    voice_dont: tuple[str, ...]
    ending: str

    length: str
    cadence: str
    structure: str
    structure_beats: tuple[str, ...]
    emotion_beats: str

    titles_max_chars: int | None
    titles_forms: tuple[str, ...]
    titles_forbid: tuple[str, ...]
    titles_samples: tuple[str, ...]

    risk_content: tuple[str, ...]
    risk_style: tuple[str, ...]
    cta: str
    gates: StrategyGates


def _obj(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _text(value: Any) -> str:
    """Only accept real scalar text; never stringify a dict into prompt noise."""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return ""


def _text_list(value: Any) -> list[str]:
    if isinstance(value, str):
        parts = _DIRECTION_SPLIT.split(value)
        return [part.strip() for part in parts if part.strip()]
    if isinstance(value, (list, tuple, set)):
        return [text for item in value if (text := _text(item))]
    return []


def _joined(value: Any) -> str:
    return "、".join(_text_list(value))


def _float(value: Any, default: float) -> float:
    try:
        return float(value) if value is not None and not isinstance(value, bool) else default
    except (TypeError, ValueError):
        return default


def _int(value: Any, default: int) -> int:
    try:
        return int(value) if value is not None and not isinstance(value, bool) else default
    except (TypeError, ValueError):
        return default


def _pillars(config: Mapping[str, Any], compact: Mapping[str, Any]) -> list[StrategyPillar]:
    raw = config.get("pillars")
    items: list[StrategyPillar] = []
    if isinstance(raw, list):
        for index, item in enumerate(raw):
            if not isinstance(item, Mapping):
                continue
            name = _text(item.get("name"))
            if not name:
                continue
            items.append(
                StrategyPillar(
                    id=_text(item.get("id")) or f"p{index + 1}",
                    name=name,
                    rule=_text(item.get("rule")),
                    share=max(0.0, min(1.0, _float(item.get("share"), 0.0))),
                )
            )
    if items:
        return items

    directions = _text_list(compact.get("content_directions")) or _text_list(
        config.get("content_directions")
    )
    if not directions:
        return []
    share = round(1.0 / len(directions), 4)
    return [
        StrategyPillar(id=f"p{index + 1}", name=name, share=share)
        for index, name in enumerate(directions)
    ]


def _structure_beats(structure: str) -> tuple[str, ...]:
    if not structure:
        return ()
    parts = _ARROW.split(structure)
    if len(parts) == 1:
        parts = [part.strip() for part in re.split(r"[；;\n]+", structure)]
    return tuple(part.strip(" 。；;") for part in parts if part.strip(" 。；;"))


def _gates(config: Mapping[str, Any]) -> StrategyGates:
    raw = config.get("editorial_gates_target")
    if not isinstance(raw, Mapping):
        return StrategyGates()

    min_bandwidth = max(0.0, min(1.0, _float(raw.get("min_bandwidth"), 0.08)))
    require_evidence_raw = raw.get("require_evidence")
    require_evidence = (
        bool(require_evidence_raw) if require_evidence_raw is not None else min_bandwidth > 0
    )
    min_sections = max(0, min(6, _int(raw.get("min_outline_sections"), 3)))
    return StrategyGates(
        configured=True,
        require_thesis=bool(raw.get("require_thesis", True)),
        min_outline_sections=min_sections,
        require_evidence=require_evidence,
        require_counterpoints=bool(raw.get("require_counterpoints", False)),
        min_bandwidth=min_bandwidth,
        require_anchors_for_factual_claims=bool(
            raw.get("require_anchors_for_factual_claims", False)
        ),
    )


def strategy_contract(config: Mapping[str, Any] | None) -> StrategyContract:
    data = dict(config) if isinstance(config, Mapping) else {}
    compact = _obj(data.get("strategy_config_for_system"))
    account = _obj(data.get("account"))
    audience = _obj(data.get("audience"))
    voice = _obj(data.get("voice"))
    rhythm = _obj(data.get("rhythm"))
    titles = _obj(data.get("titles"))
    risks = _obj(data.get("risks"))

    positioning_raw = data.get("positioning")
    positioning_obj = _obj(positioning_raw) if isinstance(positioning_raw, Mapping) else {}
    flat_positioning = _text(positioning_raw)
    positioning = (
        flat_positioning
        or _text(positioning_obj.get("one_liner"))
        or _text(positioning_obj.get("promise"))
        or _text(positioning_obj.get("metaphor"))
        or _text(compact.get("positioning"))
    )
    promise = _text(positioning_obj.get("promise")) or _text(compact.get("promise"))
    metaphor = _text(positioning_obj.get("metaphor")) or _text(compact.get("metaphor"))
    reader_takeaway = _text(positioning_obj.get("reader_takeaway")) or _text(
        compact.get("reader_takeaway")
    )

    difference_raw = positioning_obj.get("difference")
    differentiation: list[str] = []
    if isinstance(difference_raw, Mapping):
        for label, value in difference_raw.items():
            text = _text(value)
            if text:
                differentiation.append(f"{_text(label)}：{text}" if _text(label) else text)
    elif _text_list(difference_raw):
        differentiation = _text_list(difference_raw)
    for extra in _text_list(positioning_obj.get("differentiation")) + _text_list(
        data.get("differentiation")
    ):
        if extra not in differentiation:
            differentiation.append(extra)

    compact_audience = _joined(compact.get("target_audience"))
    flat_audience = _joined(data.get("target_audience"))
    audience_primary = _text(audience.get("primary")) or flat_audience or compact_audience
    audience_short = compact_audience or flat_audience or audience_primary

    pillars = tuple(_pillars(data, compact))
    directions: list[str] = [pillar.name for pillar in pillars]
    for name in [
        *_text_list(compact.get("content_directions")),
        *_text_list(data.get("content_directions")),
    ]:
        if name not in directions:
            directions.append(name)
    content_directions = tuple(directions)

    tone = _text(compact.get("tone")) or _text(voice.get("tone")) or _text(data.get("tone"))
    voice_do = tuple(_text_list(voice.get("do")) or _text_list(compact.get("voice_do")))
    voice_dont = tuple(_text_list(voice.get("dont")) or _text_list(compact.get("voice_dont")))
    ending = _text(voice.get("ending")) or _text(compact.get("ending"))

    length = (
        _text(rhythm.get("length")) or _text(compact.get("length")) or _text(data.get("length"))
    )
    structure = _text(rhythm.get("structure")) or _text(compact.get("structure"))
    structure_beats = _structure_beats(structure)

    max_chars = _int(titles.get("max_chars"), 0)
    if max_chars <= 0:
        match = _TITLE_LIMIT.search(" ".join(filter(None, [length, _text(compact.get("length"))])))
        max_chars = int(match.group(1)) if match else 0

    cta = ""
    if "cta" in compact:
        cta = _text(compact.get("cta"))
    elif "cta" in data:
        cta = _text(data.get("cta"))

    return StrategyContract(
        account_name=_text(account.get("name")) or _text(compact.get("account_name")),
        account_genre=_text(account.get("genre")) or _text(compact.get("genre")),
        positioning=positioning,
        promise=promise,
        metaphor=metaphor,
        differentiation=tuple(differentiation),
        non_goals=tuple(
            _text_list(positioning_obj.get("non_goals")) or _text_list(compact.get("non_goals"))
        ),
        reader_takeaway=reader_takeaway,
        audience_primary=audience_primary,
        audience_short=audience_short,
        audience_state=_text(audience.get("state")) or _text(compact.get("audience_state")),
        audience_allergy=tuple(
            _text_list(audience.get("allergy")) or _text_list(compact.get("allergy"))
        ),
        pillars=pillars,
        content_directions=content_directions,
        tone=tone,
        syntax=_text(voice.get("syntax")) or _text(compact.get("syntax")),
        diction=_text(voice.get("diction")) or _text(compact.get("diction")),
        stance=_text(voice.get("stance")) or _text(compact.get("stance")),
        humor=_text(voice.get("humor")) or _text(compact.get("humor")),
        voice_do=voice_do,
        voice_dont=voice_dont,
        ending=ending,
        length=length,
        cadence=_text(rhythm.get("cadence")) or _text(compact.get("cadence")),
        structure=structure,
        structure_beats=structure_beats,
        emotion_beats=_text(rhythm.get("emotion_beats")) or _text(compact.get("emotion_beats")),
        titles_max_chars=max_chars or None,
        titles_forms=tuple(
            _text_list(titles.get("forms")) or _text_list(compact.get("title_forms"))
        ),
        titles_forbid=tuple(
            _text_list(titles.get("forbid")) or _text_list(compact.get("title_forbid"))
        ),
        titles_samples=tuple(
            _text_list(titles.get("samples")) or _text_list(compact.get("title_samples"))
        ),
        risk_content=tuple(
            _text_list(risks.get("content")) or _text_list(compact.get("risk_content"))
        ),
        risk_style=tuple(_text_list(risks.get("style")) or _text_list(compact.get("risk_style"))),
        cta=cta,
        gates=_gates(data),
    )


def strategy_gates(config: Mapping[str, Any] | None) -> StrategyGates:
    return strategy_contract(config).gates


def strategy_structure_beats(config: Mapping[str, Any] | None) -> list[str]:
    return list(strategy_contract(config).structure_beats)


__all__ = [
    "StrategyContract",
    "StrategyGates",
    "StrategyPillar",
    "strategy_contract",
    "strategy_gates",
    "strategy_structure_beats",
]
