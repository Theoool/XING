"""风格样本的取数口径：哪些稿子算「作者写的」。

这条规则决定系统会不会自我强化，所以单独成模块并钉住：

- **导入的存量文章**（``source_type`` ∈ UPLOAD / URL / PASTE / IMPORT）：
  他在外面写过的东西，正是要学的对象。
- **人亲手改过的稿子**：GENERATED / CHAT 来源，但当前版本没有 ``agent`` 标记 ——
  至少被人重写过一遍。
- **不算**：当前版本带 ``agent`` 的稿子（writer / rewriter / 配方）。哪怕人把它
  署名成 READY，那仍是上一版模型的声音；拿它训练就是自我强化，越学越像 AI。

机器标记是 ``content_versions.metadata`` 里的 ``agent`` 键：写正文的 agent、
改写、配方、humanize 落版本时都会写它；人通过 API 加版本不写。
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.models.content import Content, ContentStatus, ContentVersion
from xing.models.voice import StyleExemplar

#: 没有分档时的默认档位（与 voice_service.GENERAL 同值）。
GENERAL = "GENERAL"

#: 参与指纹的正文上限。
MAX_SAMPLES = 20

#: 单篇正文上限（字）。超过就截断：一本十万字的书会把所有均值拖平。
MAX_SAMPLE_CHARS = 12000

#: 学习型来源：只要进来过就算他的存量作品。
IMPORTED_SOURCE_TYPES = ("UPLOAD", "URL", "PASTE", "IMPORT")

#: 机器写作在 content_versions.metadata 里留下的标记键。
MACHINE_MARKER_KEY = "agent"

#: 样本来源分档（诊断 / 审计用；取数规则只看 ``MACHINE_MARKER_KEY``）。
MACHINE_APPROVED_UNCHANGED = "MACHINE_APPROVED_UNCHANGED"
MACHINE_DRAFT = "MACHINE_DRAFT"
HUMAN_IMPORTED = "HUMAN_IMPORTED"
HUMAN_REWRITTEN = "HUMAN_REWRITTEN"

_ASSET_TYPES = ("ARTICLE", "POST", "NOTE")


def is_machine_version():
    """当前版本是不是机器写的：JSONB ``metadata ? 'agent'``。"""
    return ContentVersion.extra_metadata.has_key(MACHINE_MARKER_KEY)


def sample_origin(source_type: str, *, machine_authored: bool, status: str) -> str:
    """给一篇稿子贴来源标签（诊断用，不参与取数）。"""
    if machine_authored:
        return MACHINE_APPROVED_UNCHANGED if status == ContentStatus.READY else MACHINE_DRAFT
    if source_type in IMPORTED_SOURCE_TYPES:
        return HUMAN_IMPORTED
    return HUMAN_REWRITTEN


async def sample_bodies(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_type: str,
    imported_only: bool = False,
) -> list[tuple[UUID, str]]:
    """取样本正文。

    ``imported_only=True`` 只取人工导入 / 粘贴的存量文章，用来生成**范文**；
    不管哪条路径，当前版本是机器写的（``metadata.agent``）都不算样本。
    """
    query = (
        select(Content.id, ContentVersion.body)
        .join(Content, Content.id == ContentVersion.content_id)
        .where(
            Content.workspace_id == workspace_id,
            Content.deleted_at.is_(None),
            ContentVersion.version_number == Content.current_version_number,
            Content.asset_type.in_(_ASSET_TYPES),
            ~is_machine_version(),
        )
        .order_by(Content.updated_at.desc(), Content.id)
        .limit(MAX_SAMPLES)
    )
    if imported_only:
        query = query.where(Content.source_type.in_(IMPORTED_SOURCE_TYPES))
    else:
        # 定稿或导入的存量文章；但机器写的当前版本已被 ~is_machine_version() 挡掉，
        # 所以「AI 稿点个 READY」不会回流成作者样本。
        query = query.where(
            or_(
                Content.status == ContentStatus.READY,
                Content.source_type.in_(IMPORTED_SOURCE_TYPES),
            )
        )
    if content_type != GENERAL:
        query = query.where(Content.content_type == content_type)

    rows = await session.execute(query)
    samples: list[tuple[UUID, str]] = []
    for content_id, body in rows.all():
        text = (body or "").strip()
        if len(text) < 200:
            continue
        samples.append((content_id, text[:MAX_SAMPLE_CHARS]))
    return samples


async def sample_documents(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_type: str,
) -> list[tuple[UUID, str, str, str]]:
    """取整篇样本 ``(content_id, title, content_type, body)``，用于整篇仿写范文包。

    与 :func:`sample_bodies` 同一套口径：当前版本不是机器写的（无
    ``metadata.agent``）、且是已定稿或作者自己导入的稿子。唯一区别是带上标题
    与真实体裁，供渲染时标注「〈范文·ARTICLE·《…》〉」。
    """
    query = (
        select(Content.id, Content.title, Content.content_type, ContentVersion.body)
        .join(Content, Content.id == ContentVersion.content_id)
        .where(
            Content.workspace_id == workspace_id,
            Content.deleted_at.is_(None),
            ContentVersion.version_number == Content.current_version_number,
            Content.asset_type.in_(_ASSET_TYPES),
            ~is_machine_version(),
            or_(
                Content.status == ContentStatus.READY,
                Content.source_type.in_(IMPORTED_SOURCE_TYPES),
            ),
        )
        .order_by(Content.updated_at.desc(), Content.id)
        .limit(MAX_SAMPLES)
    )
    if content_type != GENERAL:
        query = query.where(Content.content_type == content_type)
    rows = await session.execute(query)
    documents: list[tuple[UUID, str, str, str]] = []
    for content_id, title, kind, body in rows.all():
        text = (body or "").strip()
        if len(text) < 200:
            continue
        documents.append(
            (content_id, str(title or "").strip(), str(kind or ""), text[:MAX_SAMPLE_CHARS])
        )
    return documents


async def title_samples(
    session: AsyncSession, *, workspace_id: UUID, content_type: str
) -> list[tuple[UUID, str]]:
    """取历史标题：和正文同一把尺子 —— 机器写的当前版本不进。"""
    query = (
        select(Content.id, Content.title)
        .join(
            ContentVersion,
            (ContentVersion.content_id == Content.id)
            & (ContentVersion.version_number == Content.current_version_number),
        )
        .where(
            Content.workspace_id == workspace_id,
            Content.deleted_at.is_(None),
            Content.asset_type.in_(_ASSET_TYPES),
            Content.title.is_not(None),
            Content.title != "",
            ~is_machine_version(),
            or_(
                Content.status == ContentStatus.READY,
                Content.source_type.in_(IMPORTED_SOURCE_TYPES),
            ),
        )
        .order_by(Content.updated_at.desc(), Content.id)
        .limit(MAX_SAMPLES * 10)
    )
    if content_type != GENERAL:
        query = query.where(Content.content_type == content_type)

    rows = await session.execute(query)
    samples: list[tuple[UUID, str]] = []
    for content_id, title in rows.all():
        text = (title or "").strip()
        if text:
            samples.append((content_id, text))
    return samples


async def exemplars_of(session: AsyncSession, version_id: UUID) -> list[tuple[str, str]]:
    """读范文。读的时候再过滤一次：旧档案里可能已经存了生成稿的范文。"""
    rows = await session.execute(
        select(StyleExemplar.role, StyleExemplar.text)
        .join(Content, Content.id == StyleExemplar.content_id)
        .join(
            ContentVersion,
            (ContentVersion.content_id == Content.id)
            & (ContentVersion.version_number == Content.current_version_number),
        )
        .where(
            StyleExemplar.version_id == version_id,
            Content.source_type.in_(IMPORTED_SOURCE_TYPES),
            ~is_machine_version(),
        )
        .order_by(StyleExemplar.role, StyleExemplar.created_at)
    )
    return [(role, text) for role, text in rows.all()]


__all__ = [
    "HUMAN_IMPORTED",
    "HUMAN_REWRITTEN",
    "IMPORTED_SOURCE_TYPES",
    "MACHINE_APPROVED_UNCHANGED",
    "MACHINE_DRAFT",
    "MACHINE_MARKER_KEY",
    "MAX_SAMPLES",
    "MAX_SAMPLE_CHARS",
    "exemplars_of",
    "is_machine_version",
    "sample_bodies",
    "sample_documents",
    "sample_origin",
    "title_samples",
]
