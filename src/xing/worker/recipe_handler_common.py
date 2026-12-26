"""recipes worker handler 的公共收尾：任务幂等查询 + 引文回指校验。

``recipes/{draft,variant,brief}_handler.py`` 三处逐字相同的「本任务是否已产出
内容」幂等查询，以及 draft/variant 两处只差错误文案的引文校验，都收在这里。
纯逻辑（``compact_text`` / ``collect_quotes`` / ``validate_fact_quotes``）不碰库；
``find_existing_task_content`` 自己开一次短读事务，不改变调用方的事务边界。
"""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID

from sqlalchemy import select

from xing.db.worker import WorkerSession
from xing.models.content import Content, ContentVersion


def compact_text(text: str) -> str:
    """去掉所有空白：引文比对只关心文字，不关心排版。"""
    return re.sub(r"\s+", "", text or "")


def collect_quotes(value: Any, path: str = "$") -> list[tuple[str, str]]:
    """Return every value stored under a field literally named ``quote``."""
    found: list[tuple[str, str]] = []
    if isinstance(value, dict):
        for key, item in value.items():
            child_path = f"{path}.{key}"
            if key == "quote":
                found.append((child_path, str(item)))
            else:
                found.extend(collect_quotes(item, child_path))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found.extend(collect_quotes(item, f"{path}[{index}]"))
    return found


def validate_fact_quotes(
    facts_used: Any,
    output: Any,
    *,
    source_text: str,
    source_error: str,
    nested_error: str,
) -> None:
    """引文必须能回指来源，且 ``output`` 里所有 ``quote`` 字段都在 facts_used 里。

    ``source_text`` 传原文即可（内部去空白后比对）；两条错误文案由调用方给
    （初稿 / 变体的措辞不同），校验逻辑完全一致。
    """
    compacted_source = compact_text(source_text)
    bad_quotes = [
        str(item.get("quote", ""))
        for item in facts_used
        if not isinstance(item, dict)
        or not str(item.get("quote", "")).strip()
        or compact_text(str(item.get("quote", ""))) not in compacted_source
    ]
    if bad_quotes:
        raise ValueError(f"{source_error}: {bad_quotes[:3]}")
    fact_quotes = {
        compact_text(str(item.get("quote", "")))
        for item in facts_used
        if isinstance(item, dict) and str(item.get("quote", "")).strip()
    }
    unknown_quotes = [
        f"{path}={quote!r}"
        for path, quote in collect_quotes(output)
        if not quote.strip() or compact_text(quote) not in fact_quotes
    ]
    if unknown_quotes:
        raise ValueError(f"{nested_error}: {unknown_quotes[:3]}")


async def find_existing_task_content(
    *, workspace_id: UUID, task_id: UUID
) -> tuple[Content, ContentVersion] | None:
    """幂等重放：取该任务已产出的内容及其当前版本；还没有则返回 None。"""
    async with WorkerSession() as session:
        row = (
            await session.execute(
                select(Content, ContentVersion)
                .join(
                    ContentVersion,
                    (ContentVersion.content_id == Content.id)
                    & (ContentVersion.version_number == Content.current_version_number),
                )
                .where(
                    Content.workspace_id == workspace_id,
                    Content.source_task_id == task_id,
                    Content.deleted_at.is_(None),
                )
                .limit(1)
            )
        ).first()
    if row is None:
        return None
    content, version = row
    return content, version


__all__ = [
    "collect_quotes",
    "compact_text",
    "find_existing_task_content",
    "validate_fact_quotes",
]
