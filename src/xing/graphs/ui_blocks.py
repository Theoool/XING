"""工具结果 → UI block 的确定性映射（纯函数；不碰 DB / services）。

映射规则写在这里而不是提示词里：可单测、可评测、不花 token、不会被提示词注入带偏。
模型只决定「查什么」（工具与参数），不决定「渲染成什么」（kind 与 props 形状）。

P0 四个块：
- ``asset_list``   ← ``content.search`` / ``knowledge.search`` 的命中
- ``task_list``    ← ``task.list`` 与 ``task.create|retry|cancel`` 的结果
- ``sources``      ← ``answer.citations``（去重后的证据清单）
- ``approval_card``← ``request_approval`` 的挂起载荷（唯一交互块）
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from pydantic import BaseModel

from xing.schemas.agent_ui import (
    MAX_BLOCK_CHARS,
    MAX_BLOCK_ITEMS,
    ApprovalCall,
    ApprovalCardBlock,
    ApprovalCardProps,
    AssetItem,
    AssetListBlock,
    AssetListProps,
    SourceItem,
    SourcesBlock,
    SourcesProps,
    TaskItem,
    TaskListBlock,
    TaskListProps,
    validate_block,
)

_SNIPPET_CHARS = 90
_TITLE_CHARS = 80
#: 一屏能读完的写工具调用数；再多就不是「确认一下」了。
_MAX_CALLS = 4

_TASK_VERB = {
    "task.create": "已创建任务",
    "task.retry": "已重试任务",
    "task.cancel": "已取消任务",
}


def _block_id(kind: str, *parts: object) -> str:
    """同一结果 → 同一 id（重发即覆盖，不重复堆块）。"""
    raw = "|".join(str(part) for part in parts)
    return f"{kind}_{hashlib.sha1(raw.encode('utf-8')).hexdigest()[:10]}"


def _clip(text: object, limit: int) -> str:
    value = " ".join(str(text or "").split())
    if len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "…"


def _score(value: object) -> float | None:
    try:
        return round(float(value), 3)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _encoded_size(block: Mapping[str, Any]) -> int:
    return len(json.dumps(block, ensure_ascii=False, default=str))


def _fit(block: dict[str, Any]) -> dict[str, Any] | None:
    """超长就砍：从尾部砍条目（标 truncated），砍空还放不下就整块丢弃。"""
    props = block.get("props")
    if not isinstance(props, dict) or not isinstance(props.get("items"), list):
        return block if _encoded_size(block) <= MAX_BLOCK_CHARS else None
    items = list(props["items"])
    while items and _encoded_size(block) > MAX_BLOCK_CHARS:
        items.pop()
        props["items"] = items
        if "truncated" in props:
            props["truncated"] = True
    return block if _encoded_size(block) <= MAX_BLOCK_CHARS else None


def _finish(model: BaseModel, *, trim: bool = True) -> list[dict[str, Any]]:
    """模型 → 校验过的 wire dict（0 或 1 个）。"""
    raw: dict[str, Any] = model.model_dump(mode="json")
    if trim:
        fitted = _fit(raw)
        if fitted is None:
            return []
        raw = fitted
    elif _encoded_size(raw) > MAX_BLOCK_CHARS:
        return []
    checked = validate_block(raw)
    return [checked] if checked is not None else []


# ---------------------------------------------------------------- 工具结果


def blocks_from_tool_result(tool: str, result: Mapping[str, Any]) -> list[dict[str, Any]]:
    """一个工具结果 → 0..1 个 block（只映射白名单工具，其余静默跳过）。"""
    if not result.get("ok"):
        return []
    data = result.get("data")
    if tool == "content.search":
        return _content_search_block(data)
    if tool == "knowledge.search":
        return _knowledge_search_block(data)
    if tool == "task.list":
        return _task_list_block(data)
    if tool in _TASK_VERB:
        return _task_one_block(tool, data)
    return []


def _content_search_block(data: Any) -> list[dict[str, Any]]:
    rows = [row for row in data if isinstance(row, Mapping)] if isinstance(data, list) else []
    items: list[AssetItem] = []
    seen: set[str] = set()
    for row in rows:
        content_id = str(row.get("content_id") or "")
        if not content_id or content_id in seen:
            continue
        seen.add(content_id)
        items.append(
            AssetItem(
                id=content_id,
                title=_clip(row.get("title") or "（无标题内容）", _TITLE_CHARS),
                snippet=_clip(row.get("content"), _SNIPPET_CHARS) or None,
                kind="CONTENT",
                score=_score(row.get("score")),
            )
        )
    return _asset_list_block("content.search", items, title="命中 {n} 篇内容")


def _knowledge_search_block(data: Any) -> list[dict[str, Any]]:
    rows = [row for row in data if isinstance(row, Mapping)] if isinstance(data, list) else []
    items: list[AssetItem] = []
    seen: set[str] = set()
    for row in rows:
        asset_id = str(row.get("asset_id") or row.get("item_id") or "")
        if not asset_id or asset_id in seen:
            continue
        seen.add(asset_id)
        title = row.get("item_title") or row.get("filename") or "（无标题知识）"
        items.append(
            AssetItem(
                id=asset_id,
                title=_clip(title, _TITLE_CHARS),
                snippet=_clip(row.get("content"), _SNIPPET_CHARS) or None,
                kind=str(row.get("item_kind") or "KNOWLEDGE")[:32],
                score=_score(row.get("score")),
            )
        )
    return _asset_list_block("knowledge.search", items, title="命中 {n} 条知识")


def _asset_list_block(source: str, items: list[AssetItem], *, title: str) -> list[dict[str, Any]]:
    if not items:
        return []
    total = len(items)
    shown = items[:MAX_BLOCK_ITEMS]
    block = AssetListBlock(
        id=_block_id("asset_list", source, *[item.id for item in shown]),
        title=title.format(n=total),
        props=AssetListProps(items=shown, total=total, truncated=total > MAX_BLOCK_ITEMS),
    )
    return _finish(block)


def _task_item(row: Mapping[str, Any]) -> TaskItem | None:
    task_id = str(row.get("id") or "")
    if not task_id:
        return None
    return TaskItem(
        id=task_id,
        task_type=str(row.get("task_type") or "task")[:64],
        status=str(row.get("status") or "PENDING")[:32],
        created_at=str(row.get("created_at") or "") or None,
    )


def _task_list_block(data: Any) -> list[dict[str, Any]]:
    rows = [row for row in data if isinstance(row, Mapping)] if isinstance(data, list) else []
    items = [item for item in (_task_item(row) for row in rows) if item is not None]
    if not items:
        return []
    total = len(items)
    shown = items[:MAX_BLOCK_ITEMS]
    block = TaskListBlock(
        id=_block_id("task_list", "task.list", *[item.id for item in shown]),
        title=f"{total} 个任务",
        props=TaskListProps(items=shown, truncated=total > MAX_BLOCK_ITEMS),
    )
    return _finish(block)


def _task_one_block(tool: str, data: Any) -> list[dict[str, Any]]:
    if not isinstance(data, Mapping) or data.get("error"):
        return []
    item = _task_item(data)
    if item is None:
        return []
    block = TaskListBlock(
        id=_block_id("task_list", tool, item.id, item.status),
        title=_TASK_VERB.get(tool, "任务"),
        props=TaskListProps(items=[item]),
    )
    return _finish(block)


# ---------------------------------------------------------------- 引用


def blocks_from_citations(citations: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """``answer.citations`` → 一个 ``sources`` 块（没有引用就没有块）。"""
    items: list[SourceItem] = []
    seen: set[tuple[str, str]] = set()
    truncated = False
    for citation in citations:
        ctype = str(citation.get("type") or "").strip()
        cid = str(citation.get("id") or "").strip()
        if not ctype or not cid or (ctype, cid) in seen:
            continue
        seen.add((ctype, cid))
        if len(items) >= MAX_BLOCK_ITEMS:
            truncated = True
            break
        label = str(citation.get("label") or "").strip()
        title = citation.get("title") or label or ctype
        items.append(
            SourceItem(
                n=len(items) + 1,
                type=ctype[:32],
                id=cid[:80],
                title=_clip(title, _TITLE_CHARS),
                label=label[:80] or None,
                snippet=str(citation.get("snippet") or "")[:200] or None,
            )
        )
    if not items:
        return []
    block = SourcesBlock(
        id=_block_id("sources", *[f"{item.type}:{item.id}" for item in items]),
        title=f"{len(items)} 条依据",
        props=SourcesProps(items=items, truncated=truncated),
    )
    return _finish(block)


# ---------------------------------------------------------------- 审批


def approval_card_block(
    *,
    run_id: str,
    calls: Sequence[Mapping[str, Any]],
    question: str,
    state: Literal["pending", "approved", "rejected"] = "pending",
) -> dict[str, Any] | None:
    """``approval_request`` 的载荷 → ``approval_card`` 块（同一个 run 恒定 id）。"""
    parsed: list[ApprovalCall] = []
    for call in list(calls)[:_MAX_CALLS]:
        tool = str(call.get("tool") or "").strip()
        if not tool:
            continue
        raw_args = call.get("args")
        args = _shrink_args(raw_args if isinstance(raw_args, Mapping) else {})
        parsed.append(ApprovalCall(tool=tool[:64], args=args, summary=_call_summary(args)))
    if not parsed:
        return None
    block = ApprovalCardBlock(
        id=_block_id("approval_card", run_id, *[call.tool for call in parsed]),
        title="等待你确认",
        props=ApprovalCardProps(
            run_id=run_id[:64],
            question=_clip(question or "以下写操作需要你确认后才会执行", 120),
            calls=parsed,
            state=state,
        ),
    )
    found = _finish(block, trim=False)
    return found[0] if found else None


def _shrink_args(args: Mapping[str, Any]) -> dict[str, Any]:
    """审批卡只放「看清要做什么」所需的那点参数：小标量原样，长值 / 嵌套值压成短串。"""
    out: dict[str, Any] = {}
    for key, value in list(args.items())[:6]:
        name = str(key)[:32]
        if isinstance(value, (bool, int, float)) or value is None:
            out[name] = value
        elif isinstance(value, str):
            out[name] = _clip(value, 48)
        else:
            out[name] = _clip(json.dumps(value, ensure_ascii=False, default=str), 48)
    return out


def _call_summary(args: Mapping[str, Any]) -> str | None:
    if not args:
        return None
    pairs = [f"{key}={_clip(value, 24)}" for key, value in list(args.items())[:4]]
    return _clip(" · ".join(pairs), 120) or None


__all__ = [
    "approval_card_block",
    "blocks_from_citations",
    "blocks_from_tool_result",
]
