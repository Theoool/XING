"""补授权：hotlist_snapshots 对 xing_worker 的读写权限。

0085 新建 ``hotlist_snapshots`` 时漏了给 ``xing_worker`` 授权（``worker_role.sql``
末尾已补，但已存在的开发库/生产库不会自动重跑那个脚本）。后果是 worker 的
热榜采集协程每一轮都在 ``INSERT INTO hotlist_snapshots`` 处报
``permission denied``，整轮采集回滚 —— 热榜停在旧快照。

这里只补 GRANT，与 ``scripts/worker_role.sql`` 的授权范围保持一致：
- 源表与当前榜：worker 调度协程读写，可删（清理过期源/条目）；
- 历史快照：只追加与保留期清理，不给 UPDATE（快照写错就重采，不能改历史）。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0089_worker_hotlist_grants"
down_revision: str | None = "0088_rls_write_guards"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                IF EXISTS (
                    SELECT 1 FROM information_schema.tables
                     WHERE table_schema = 'public' AND table_name = 'hotlist_sources'
                ) THEN
                    EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON hotlist_sources TO xing_worker';
                END IF;
                IF EXISTS (
                    SELECT 1 FROM information_schema.tables
                     WHERE table_schema = 'public' AND table_name = 'hotlist_items'
                ) THEN
                    EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON hotlist_items TO xing_worker';
                END IF;
                IF EXISTS (
                    SELECT 1 FROM information_schema.tables
                     WHERE table_schema = 'public' AND table_name = 'hotlist_snapshots'
                ) THEN
                    EXECUTE 'GRANT SELECT, INSERT, DELETE ON hotlist_snapshots TO xing_worker';
                    EXECUTE 'REVOKE UPDATE, TRUNCATE ON hotlist_snapshots FROM xing_worker';
                END IF;
            END IF;
        END
        $$
        """
    )


def downgrade() -> None:
    # 权限是修复而非新能力，回滚不撤销（否则热榜会再次瘫痪）。
    pass
