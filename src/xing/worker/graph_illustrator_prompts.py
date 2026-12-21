"""配图域的提示词与计划兜底（从 graph_illustrator_support 拆出，控制单文件体量）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from xing.content import segments as segment_tools
from xing.core.errors import NonRetryableError
from xing.media.style_presets import style_prompt
from xing.media.vision import match_score as _vision_score
from xing.models.content import Content, ContentVersion
from xing.models.media import IllustrationSlot
from xing.schemas.illustration import IllustrationPlan, PlannedSlot

if TYPE_CHECKING:
    from xing.worker.graph_illustrator_support import InspectedLibrary, InspectedWeb


PLAN_SYSTEM_PROMPT = """你是微信公众号的配图编辑。给定一篇已经写完的中文文章，拆出配图槽位。

要求：
1. 必须有且只有 1 个封面槽位（role=COVER），anchor_segment_index / anchor_segment_hash 留空。
2. 内文槽位 2~4 个（role=INLINE），每个锚定到一段的 index 和 hash。
3. 内文槽位不能落在同一段，且两槽之间至少隔 1 段。
4. 每个槽位写 purpose（为什么这里需要图）、visual_brief（画面：主体/环境/光线/情绪）、
   search_queries（2~3 条可拍摄的具体场景，中英文都可，不要写抽象主题）。
5. 不要让图里出现文字；数据图会走模板，不要为数字配图。
6. 不要要求「真实新闻照片」「现场拍摄」；生成图不能伪装成纪实照片。
7. 封面优先用文章开头最具体的物件/场景；内文优先用能承上启下的画面。
8. 每个槽位必须写两个 brief：
   - search_brief：只写一个可拍摄的主体/场景，最多 2 个关键元素，给搜图和视觉复核用；
     不要写「无文字」「暖光」「背景虚化」这类附加条件。
   - visual_brief：完整理想画面，给 AI 生图用，可以包含光线、构图、情绪和附加元素。

只输出 JSON，不要 Markdown 代码块。"""

DECISION_SYSTEM_PROMPT = """你是配图编辑，要从候选里为槽位选一张图，或决定生成/跳过。

来源优先级：
1. 用户素材库（LIBRARY）—— 优先复用，成本最低。
2. 网络图片（WEB）—— Pexels 等；授权明确优先。
3. AI 生图（GENERATE）—— 只有前两者都没有合适图时才用。

判定标准：
- 画面必须能对应 visual_brief 的具体主体/场景，不要选「抽象氛围图」。
- 构图要给正文留空间；横图优先，避免大段文字/水印。
- 授权：LICENSE_FREE / CC / PUBLIC_DOMAIN / OWNED 可直接用；
  UNKNOWN 在开关打开时可用，但 reason 要写清来源；ALL_RIGHTS_RESERVED 不能用。
- 分数 0~1；0.72 以上才允许自动挂。
- 素材库/网络候选只要最高 vision >= 0.45，且没有 watermark/text/BLOCK，
  就优先 USE_WEB/USE_LIBRARY；不要为了“完美匹配”直接生成。
- GENERATE 只在最高 vision < 0.45 或全部候选不可用时使用；SKIP 只用于确实没有可用图。
- 不要编造 asset_id / web_index，只能从给定候选里选。

只输出 JSON，不要 Markdown 代码块。"""


def _fallback_plan(
    segments: list[segment_tools.Segment], max_inline: int
) -> IllustrationPlan:
    if not segments:
        raise NonRetryableError("正文没有可锚定的段落", code="NO_SEGMENTS")
    count = min(max_inline, max(2, len(segments) - 1), 4)
    indexes: list[int] = []
    if len(segments) >= 2:
        indexes.append(1)
    for index in (len(segments) // 2, len(segments) - 1):
        if index not in indexes and len(indexes) < count:
            indexes.append(index)
    for index in range(2, len(segments)):
        if len(indexes) >= count:
            break
        if all(abs(index - item) >= 2 for item in indexes):
            indexes.append(index)
    indexes = sorted(indexes[:count])

    slots: list[PlannedSlot] = [
        PlannedSlot(
            role="COVER",
            purpose="用文章开头最具体的物件/场景建立画面",
            search_brief=_query_from_text(segments[0].text),
            visual_brief=segments[0].text[:160],
            search_queries=[_query_from_text(segments[0].text)],
            aspect_ratio="16:9",
            alt_hint=segments[0].text[:120],
        )
    ]
    for index in indexes:
        text = segments[index].text
        slots.append(
            PlannedSlot(
                role="INLINE",
                anchor_segment_index=index,
                anchor_segment_hash=segments[index].hash,
                purpose="承接这一段的具体画面",
                search_brief=_query_from_text(text),
                visual_brief=text[:160],
                search_queries=[_query_from_text(text)],
                aspect_ratio="16:9",
                alt_hint=text[:120],
            )
        )
    return IllustrationPlan(slots=slots, why_cover="开头物件最具象", style_notes="fallback")


def _ensure_plan_shape(
    plan: IllustrationPlan, segments: list[segment_tools.Segment], max_inline: int
) -> IllustrationPlan:
    covers = [slot for slot in plan.slots if slot.role == "COVER"]
    inlines = [slot for slot in plan.slots if slot.role == "INLINE"]
    if len(covers) != 1:
        plan = _fallback_plan(segments, max_inline)
        covers = [slot for slot in plan.slots if slot.role == "COVER"]
        inlines = [slot for slot in plan.slots if slot.role == "INLINE"]
    if not 2 <= len(inlines) <= 4:
        plan = _fallback_plan(segments, max_inline)
    return plan


def _plan_prompt(
    content: Content,
    version: ContentVersion,
    segments: list[segment_tools.Segment],
    max_inline: int,
    style_key: str = "editorial_film",
) -> str:
    lines = [
        f"标题：{content.title}",
        f"版本：v{version.version_number}",
        f"内文槽位数量：{max_inline}",
        f"画面风格要求：{style_prompt(style_key)}",
        "段落（index / hash / 前 160 字）：",
    ]
    for segment in segments:
        lines.append(
            f"[{segment.index}] {segment.hash} | {segment.text[:160].replace(chr(10), ' ')}"
        )
    lines.append(
        "请按 JSON 输出 slots。封面 anchor_segment_index 和 anchor_segment_hash 必须是 null；"
        "内文必须抄写对应段的 index 与 hash。"
        "每个槽位都要有 search_brief（单主体）和 visual_brief（完整画面）；"
        "visual_brief 必须服从上面的统一画面风格。"
    )
    return "\n".join(lines)


def _decision_prompt(
    content: Content,
    slot: IllustrationSlot,
    version: ContentVersion,
    library: list[InspectedLibrary],
    web_results: list[InspectedWeb],
) -> str:
    lines = [
        f"文章：{content.title}（v{version.version_number}）",
        f"槽位：{slot.role} / {slot.aspect_ratio}",
        f"用途：{slot.purpose}",
        f"画面风格：{style_prompt(slot.style_key)}",
        f"搜图要求（视觉复核用）：{slot.search_brief or slot.visual_brief}",
        f"理想画面（AI 生图用）：{slot.visual_brief}",
        "素材库候选：",
    ]
    if library:
        for library_item in library:
            hit = library_item.hit
            library_vision = library_item.vision
            lines.append(
                f"- asset_id={hit.asset.id} | base={hit.score:.2f} | "
                f"vision={_vision_score(library_vision):.2f} | "
                "caption="
                f"{library_vision.caption if library_vision else (hit.asset.caption or '')} | "
                f"scene={library_vision.scene if library_vision else ''} | "
                f"safety={library_vision.safety if library_vision else 'UNCHECKED'} | "
                f"text={library_vision.text_in_image if library_vision else '?'} | "
                f"watermark={library_vision.watermark if library_vision else '?'} | "
                f"license={hit.asset.license_type} | "
                f"vision_reason={library_vision.reason if library_vision else hit.reason}"
            )
    else:
        lines.append("- 无")
    lines.append("网络候选（Pexels）：")
    if web_results:
        for index, web_item in enumerate(web_results):
            result = web_item.result
            web_vision = web_item.vision
            lines.append(
                f"- web_index={index} | provider={result.provider} | title={result.title or ''} | "
                f"author={result.author or ''} | license={result.license_type} | "
                f"size={result.width}x{result.height} | "
                f"vision={_vision_score(web_vision):.2f} | "
                f"scene={web_vision.scene if web_vision else ''} | "
                f"safety={web_vision.safety if web_vision else 'UNCHECKED'} | "
                f"text={web_vision.text_in_image if web_vision else '?'} | "
                f"watermark={web_vision.watermark if web_vision else '?'} | "
                f"vision_reason={web_vision.reason if web_vision else '未做视觉复核'}"
            )
    else:
        lines.append("- 无")
    lines.append(
        "请输出 SlotDecision：优先 USE_LIBRARY；其次 USE_WEB；都没有就 GENERATE 或 SKIP。"
        "vision 分数低于 0.45、watermark/text=true、safety=BLOCK 的不要选。"
        "最高 vision >= 0.45 时优先用现有图；只有都低于 0.45 才 GENERATE。"
        "不要编造 asset_id / web_index。"
    )
    return "\n".join(lines)


def _query_from_text(text: str) -> str:
    clean = " ".join(text.replace("\n", " ").split())
    return clean[:40] or "article illustration"


def _segments(version: ContentVersion) -> list[segment_tools.Segment]:
    metadata = version.extra_metadata or {}
    stored = metadata.get("segments")
    if isinstance(stored, list) and stored:
        return [
            segment_tools.Segment(
                index=int(item["index"]),
                kind=str(item["kind"]),
                text=str(item["text"]),
                start=0,
                end=len(str(item["text"])),
                hash=str(item["hash"]),
            )
            for item in stored
            if isinstance(item, dict) and "index" in item and "hash" in item and "text" in item
        ]
    return segment_tools.split(version.body)
