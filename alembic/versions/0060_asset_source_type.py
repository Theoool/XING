"""external_events.source_type 增加 ASSET（自有资产引文）。

创意卡 → 简报 → 初稿这条链过去没有任何可编号的证据：引文只以「原文依据：…」
的形式抄进简报要点，写作阶段无法引用，成稿必然零锚点。把资产引文落成
``source_type='ASSET'`` 的事件之后，编号不变量（简报编号 = 正文编号 =
``topic_events`` 可反查）才覆盖到这条入口。

DDL 是唯一改动：不改数据、不回填。热门话题与事件列表按这个值过滤 ——
自有资产不是「外面发生了什么」。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0060_asset_source_type"
down_revision: str | None = "0059_style_exemplar_embedding"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ALLOWED = ("NEWS", "SEARCH", "SOCIAL", "RSS", "API", "MANUAL", "OTHER", "ASSET")
_LEGACY = ("NEWS", "SEARCH", "SOCIAL", "RSS", "API", "MANUAL", "OTHER")


def _check(values: tuple[str, ...]) -> str:
    joined = ", ".join(f"'{value}'" for value in values)
    return (
        "ALTER TABLE external_events "
        "ADD CONSTRAINT external_events_source_type_check "
        f"CHECK (source_type IN ({joined}))"
    )


def upgrade() -> None:
    op.execute(
        "ALTER TABLE external_events "
        "DROP CONSTRAINT IF EXISTS external_events_source_type_check"
    )
    op.execute(_check(_ALLOWED))


def downgrade() -> None:
    # 降级不能让 ASSET 行变成孤儿：先折回 MANUAL（语义最近），再恢复窄约束。
    # external_id 带 ``asset:`` 前缀，不会与既有行撞唯一键。
    op.execute(
        "UPDATE external_events SET source_type = 'MANUAL' "
        "WHERE source_type = 'ASSET'"
    )
    op.execute(
        "ALTER TABLE external_events "
        "DROP CONSTRAINT IF EXISTS external_events_source_type_check"
    )
    op.execute(_check(_LEGACY))
