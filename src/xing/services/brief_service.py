"""把工作区配置编译成判据（``workspace_briefs``）。

这里要解决的是旧链路的根因：``strategy_config`` 被整体当成关键词表，
于是「不喊口号，不写「在这个时代」」这样的整句、账号名「云中旧时」、
标题格式术语「感叹号」「数字列表」全部进了词表，命中数恒为 0。
实测 9400 条待调研线索相关性均值 0.0071，排序 98.6% 由新鲜度决定。

编译做的是**翻译**：把 ``pillar.rule`` 里那句「必须有一个具体到能拍照的画面」
翻成可核对的条件（「有一个可指认的场景：地点 + 动作」），把「不写探店不写测评」
翻成禁令。这样判据才是内容级的，而不是栏目名级的。

``share`` 一律取配置原值，不采信模型给的比例 —— 份量是用户的决定，
模型只负责把规则说清楚。

模型不可用时退回规则版（按标点切分 rule，否定句进 must_not）。
规则版明显更粗，但它是确定性的，能让整条链路在没有 key 的环境里跑通。
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import structlog
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.config import settings
from xing.creative import diversity
from xing.creative.strategy_config import StrategyContract, strategy_contract
from xing.llm import direct
from xing.models.content import Content
from xing.models.core import Workspace
from xing.models.lead import WorkspaceBrief
from xing.models.profile import IpProfile
from xing.models.runtime import LlmPurpose
from xing.models.strategy import Strategy, StrategyStatus
from xing.models.topic import Topic, TopicStatus
from xing.prompts.brief_compiler import SYSTEM_PROMPT as BRIEF_COMPILER_SYSTEM

log = structlog.get_logger(__name__)

#: 编译 prompt 的版本。改 prompt 等于换判据，旧 brief 必须失效。
_COMPILER_VERSION = "c2"

#: 资产与历史选题只取最近这些条喂给模型：再多也只是重复同类，不增加信息。
_ASSET_SAMPLE = 30
_TOPIC_SAMPLE = 20

_NEGATION = re.compile(r"^(不|别|勿|禁|避免|不要|不能|不得|拒绝)")

class CompiledPillar(BaseModel):
    """一个栏目被翻译成的可核对条件。id / name 必须原样返回。"""

    id: str = Field(description="配置里的 id，原样返回")
    name: str = Field(description="配置里的栏目名，原样返回")
    must_have: list[str] = Field(description="2~4 条：素材里必须存在什么，要能在原文里指认")
    must_not: list[str] = Field(default_factory=list, description="1~3 条：这个栏目明确不要的东西")
    example_angles: list[str] = Field(
        default_factory=list, description="1~2 个角度：从这个栏目写会怎么写，不超过 25 字"
    )
    content_terms: list[str] = Field(
        default_factory=list, description="5~10 个具体的题材词，不要栏目名或抽象概念"
    )


class CompiledBrief(BaseModel):
    """账号判据的模型输出契约。"""

    identity: str = Field(description="替谁、用什么口吻、写什么、不写什么，不超过 60 字")
    pillars: list[CompiledPillar] = Field(description="与配置栏目一一对应")
    guards: list[str] = Field(default_factory=list, description="全局内容红线，逐条可核对")


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _fingerprint(payload: dict[str, Any]) -> str:
    """输入快照的指纹。配置一动，判据版本就变，旧判定自然失效。"""
    digest = hashlib.sha256(f"{_COMPILER_VERSION}\x00{_dumps(payload)}".encode())
    return f"b{_COMPILER_VERSION}-{digest.hexdigest()[:16]}"


def _split_clauses(text: str) -> list[str]:
    parts = re.split(r"[。；;\n]+", text or "")
    return [p.strip(" ，,、") for p in parts if p.strip(" ，,、")]


def _rule_pillar(raw: dict[str, Any], index: int) -> dict[str, Any]:
    """没有模型时的兜底：按标点把 rule 切成条件，否定句进 must_not。"""
    rule = str(raw.get("rule") or "")
    must_have = [c for c in _split_clauses(rule) if not _NEGATION.match(c)]
    must_not = [c for c in _split_clauses(rule) if _NEGATION.match(c)]
    if not must_have and rule:
        must_have = [rule]
    return {
        "id": str(raw.get("id") or f"p{index + 1}"),
        "name": str(raw.get("name") or ""),
        "must_have": must_have,
        "must_not": must_not,
        "example_angles": [],
        "content_terms": [],
    }


def _compose_prompt(
    *,
    config: dict[str, Any],
    profile: IpProfile | None,
    assets: list[str],
    topics: list[str],
) -> str:
    contract: StrategyContract = strategy_contract(config)
    lines = ["## 账号", f"栏目体裁：{contract.account_genre or '未知'}"]

    if profile is not None:
        lines += [
            f"定位：{profile.positioning or '未填'}",
            f"差异化：{profile.differentiation or '未填'}",
            f"目标读者：{profile.target_audience or '未填'}",
        ]
        if profile.audience_pain:
            pains = [ln.strip() for ln in profile.audience_pain.splitlines() if ln.strip()]
            lines.append("读者痛点：")
            lines.extend(f"- {ln}" for ln in pains)

    if contract.tone or contract.voice_do or contract.voice_dont:
        lines.append("## 口吻与写法")
        normalized_do, ending = diversity.normalize_voice_rules(
            {"do": list(contract.voice_do), "ending": contract.ending}
        )
        lines.extend(f"- 要：{item}" for item in normalized_do)
        lines.extend(f"- 不要：{item}" for item in contract.voice_dont)
        for key, value in (
            ("句法", contract.syntax),
            ("用词", contract.diction),
            ("态度", contract.stance),
            ("幽默", contract.humor),
        ):
            if value:
                lines.append(f"- {key}：{value}")
        if ending:
            lines.append(f"- ending：{ending}")

    lines.append("## 形态")
    if contract.length:
        lines.append(f"- 篇幅：{contract.length}")
    if contract.cadence:
        lines.append(f"- 更新节奏：{contract.cadence}")
    if contract.structure:
        lines.append(f"- 叙事结构：{contract.structure}")
    if contract.titles_max_chars or contract.titles_forms:
        lines.append(
            f"- 标题：不超 {contract.titles_max_chars or 12} 字，"
            f"允许 {list(contract.titles_forms)}"
        )
    if contract.titles_forbid:
        lines.append(f"- 标题禁止：{list(contract.titles_forbid)}")

    lines.append("## 栏目（份额与名称原样保留，只补充可核对的条件）")
    lines.append(
        _dumps(
            [
                {
                    "id": pillar.id or f"p{index + 1}",
                    "name": pillar.name,
                    "share": pillar.share,
                    "rule": pillar.rule,
                }
                for index, pillar in enumerate(contract.pillars)
            ]
        )
    )

    if assets:
        lines.append("## 他最近写过的资产标题（用来校准什么叫「他会写」）")
        lines.extend(f"- {title}" for title in assets)
    if topics:
        lines.append("## 他亲自选中的选题（最强的口味样本）")
        lines.extend(f"- {title}" for title in topics)

    lines.append("## 输出")
    lines.append("按结构化 schema 返回 identity / pillars / guards；字段含义见各字段描述。")
    lines.append(
        "must_have 必须具体到能在原文里指认（例如「有一个地点 + 一个动作」），"
        "不能写「有共鸣」「有价值」「有深度」这类无法核对的空话。"
        "must_not 从 rule 的否定句与全局红线里来。"
        "example_angles 用他的语气，不要模仿他的旧标题句式。"
        "content_terms 是给检索用的：具体的、会出现在新闻标题或生活场景里的名词或动词短语"
        "（例如「地铁」「理发店」「体检」「父母」「外卖」「算法」「云南」），"
        "不要放栏目名、不要放抽象概念、不要放「有共鸣」这类无法检索的词。"
    )
    return "\n".join(lines)


def _merge_pillars(
    config_pillars: list[dict[str, Any]], model_pillars: list[Any] | None
) -> list[dict[str, Any]]:
    """模型给的条件要落回配置里的栏目；对不上的栏目走规则兜底，不丢。"""
    by_id = {}
    by_name = {}
    for item in model_pillars or []:
        if not isinstance(item, dict):
            continue
        if item.get("id"):
            by_id[str(item["id"])] = item
        if item.get("name"):
            by_name[str(item["name"]).strip()] = item

    merged: list[dict[str, Any]] = []
    for index, raw in enumerate(config_pillars):
        pid = f"p{index + 1}"
        name = str(raw.get("name") or "").strip()
        fallback = _rule_pillar(raw, index)
        candidate = by_id.get(pid) or by_name.get(name) or {}

        must_have = [str(x).strip() for x in candidate.get("must_have") or [] if str(x).strip()]
        must_not = [str(x).strip() for x in candidate.get("must_not") or [] if str(x).strip()]
        angles = [
            str(x).strip() for x in candidate.get("example_angles") or [] if str(x).strip()
        ]
        terms = [str(x).strip() for x in candidate.get("content_terms") or [] if str(x).strip()]

        merged.append(
            {
                "id": pid,
                "name": name,
                # 份额只认配置：模型不参与分配份量。
                "share": float(raw.get("share") or 0),
                "rule": str(raw.get("rule") or ""),
                "must_have": must_have or fallback["must_have"],
                "must_not": must_not or fallback["must_not"],
                "example_angles": angles,
                "content_terms": terms,
            }
        )
    return merged


async def _snapshot(
    session: AsyncSession, workspace_id: UUID
) -> tuple[dict[str, Any], dict[str, Any], IpProfile | None, list[str], list[str]]:
    strategy = (
        await session.execute(
            select(Strategy).where(
                Strategy.workspace_id == workspace_id,
                Strategy.status == StrategyStatus.ACTIVE,
            )
        )
    ).scalar_one_or_none()
    config: dict[str, Any] = {}
    if strategy is not None and strategy.current_version is not None:
        config = strategy.current_version.strategy_config or {}

    profile = (
        await session.execute(select(IpProfile).where(IpProfile.workspace_id == workspace_id))
    ).scalar_one_or_none()

    assets = list(
        (
            await session.execute(
                select(Content.title)
                .where(Content.workspace_id == workspace_id, Content.deleted_at.is_(None))
                .order_by(Content.created_at.desc())
                .limit(_ASSET_SAMPLE)
            )
        )
        .scalars()
        .all()
    )
    picked = list(
        (
            await session.execute(
                select(Topic.title)
                .where(Topic.workspace_id == workspace_id, Topic.status == TopicStatus.SELECTED)
                .order_by(Topic.selected_at.desc().nullslast())
                .limit(_TOPIC_SAMPLE)
            )
        )
        .scalars()
        .all()
    )

    snapshot = {
        "strategy": config,
        "profile": {
            field: getattr(profile, field, None)
            for field in ("headline", "positioning", "differentiation", "target_audience",
                          "audience_pain", "domain")
        }
        if profile is not None
        else {},
        "assets": assets,
        "topics": picked,
    }
    return snapshot, config, profile, assets, picked


async def get_brief(
    session: AsyncSession,
    workspace_id: UUID,
    *,
    refresh: bool = False,
    allow_compile: bool = True,
) -> WorkspaceBrief:
    """取当前判据；配置没变就复用，变了就重编（旧版自动停用）。

    ``allow_compile=False`` 用于 GET：只读已有版本；没有缓存时用规则版临时判据，
    不调用模型、不写数据库。需要落库的显式动作再走 ``allow_compile=True``。
    """
    snapshot, config, profile, assets, picked = await _snapshot(session, workspace_id)
    version = _fingerprint(snapshot)

    existing = (
        await session.execute(
            select(WorkspaceBrief).where(
                WorkspaceBrief.workspace_id == workspace_id,
                WorkspaceBrief.version == version,
            )
        )
    ).scalar_one_or_none()
    if existing is not None and not refresh:
        if not existing.is_active:
            await _deactivate_all(session, workspace_id)
            existing.is_active = True
            await session.flush()
        return existing

    return await _compile(
        session,
        workspace_id=workspace_id,
        version=version,
        snapshot=snapshot,
        config=config,
        profile=profile,
        assets=assets,
        topics=picked,
        allow_model=allow_compile,
        persist=allow_compile,
    )


async def _deactivate_all(session: AsyncSession, workspace_id: UUID) -> None:
    """停用该工作区所有生效版。

    必须发生在插入新行之前：``workspace_briefs_one_active`` 是部分唯一索引，
    两行同时 ``is_active`` 会在 flush 期直接冲突，而不是等到 commit。
    """
    rows = (
        await session.execute(
            select(WorkspaceBrief).where(
                WorkspaceBrief.workspace_id == workspace_id, WorkspaceBrief.is_active.is_(True)
            )
        )
    ).scalars()
    for row in rows:
        row.is_active = False
    await session.flush()


async def _compile(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    version: str,
    snapshot: dict[str, Any],
    config: dict[str, Any],
    profile: IpProfile | None,
    assets: list[str],
    topics: list[str],
    allow_model: bool = True,
    persist: bool = True,
) -> WorkspaceBrief:
    contract = strategy_contract(config)
    config_pillars = [pillar.as_dict() for pillar in contract.pillars]
    compiled_by = "rule"
    model_name: str | None = None
    identity = _fallback_identity(profile, contract)
    guards = list(contract.risk_content)
    pillars = [_rule_pillar(p, i) for i, p in enumerate(config_pillars)]

    # 没有生效战略时不去问模型：它只会编一份没有依据的判据。
    if config_pillars and allow_model:
        parsed = await _ask_model(
            workspace_id=workspace_id,
            config=config,
            profile=profile,
            assets=assets,
            topics=topics,
        )
        if parsed is not None:
            model_name = settings.llm_model
            compiled_by = "llm"
            identity = str(parsed.get("identity") or identity)[:200]
            pillars = _merge_pillars(config_pillars, parsed.get("pillars"))
            extra = [str(g).strip() for g in parsed.get("guards") or [] if str(g).strip()]
            guards = list(dict.fromkeys([*guards, *extra]))

    brief = WorkspaceBrief(
        workspace_id=workspace_id,
        version=version,
        identity=identity,
        pillars=pillars,
        guards=guards,
        title_rules={
            "max_chars": contract.titles_max_chars or 12,
            "forms": list(contract.titles_forms),
            "forbid": list(contract.titles_forbid),
            "samples": list(contract.titles_samples),
        },
        source_snapshot={
            "pillars": len(config_pillars),
            "assets": len(assets),
            "topics": len(topics),
            "has_profile": profile is not None,
            "compiled_by": compiled_by,
        },
        is_active=True,
        compiled_by=compiled_by,
        model=model_name,
        created_at=datetime.now(UTC),
    )
    if not persist:
        return brief
    await _deactivate_all(session, workspace_id)
    session.add(brief)
    try:
        await session.flush()
    except IntegrityError:
        # 并发编译：另一路已经写进同一版本，复用它。
        await session.rollback()
        found = (
            await session.execute(
                select(WorkspaceBrief).where(
                    WorkspaceBrief.workspace_id == workspace_id,
                    WorkspaceBrief.version == version,
                )
            )
        ).scalar_one()
        return found

    log.info(
        "lead.brief_compiled",
        workspace_id=str(workspace_id),
        version=version,
        pillars=len(pillars),
        compiled_by=compiled_by,
    )
    return brief


def _fallback_identity(
    profile: IpProfile | None, contract: StrategyContract | None = None
) -> str:
    parts: list[str] = []
    if profile is not None:
        parts.extend(p for p in (profile.positioning, profile.differentiation) if p)
    if contract is not None:
        if contract.positioning and contract.positioning not in parts:
            parts.append(contract.positioning)
        parts.extend(item for item in contract.differentiation[:1] if item not in parts)
    return ("；".join(parts) or "第一人称，写具体的事，落到一个不讨好的判断。")[:200]


async def _ask_model(
    *,
    workspace_id: UUID,
    config: dict[str, Any],
    profile: IpProfile | None,
    assets: list[str],
    topics: list[str],
) -> dict[str, Any] | None:
    """问模型要判据。任何失败都返回 None，由调用方退回规则版。"""
    prompt = _compose_prompt(config=config, profile=profile, assets=assets, topics=topics)
    run_id = await direct.start_run(
        direct.RunSpec(
            workspace_id=workspace_id,
            agent_name="brief_compiler",
            goal="编译账号判据",
            max_steps=2,
            max_cost=Decimal("0.2"),
        )
    )
    try:
        step_no = await direct.begin_step(run_id)
        draft = await direct.call_structured(
            run_id,
            purpose=LlmPurpose.ANALYZE,
            step_no=step_no,
            system=BRIEF_COMPILER_SYSTEM,
            prompt=prompt,
            schema=CompiledBrief,
            max_output_tokens=1400,
        )
        await direct.finish_run(run_id, output=draft.model_dump(mode="json"))
        return draft.model_dump(mode="json")
    except Exception as exc:  # noqa: BLE001 —— 任何故障都应退回规则版而不是拖垮请求
        log.warning("lead.brief_compile_failed", error=str(exc)[:200])
        await direct.close_run_safely(run_id, exc)
        return None


async def workspace_exists(session: AsyncSession, workspace_id: UUID) -> bool:
    return (
        await session.execute(select(Workspace.id).where(Workspace.id == workspace_id))
    ).scalar_one_or_none() is not None
