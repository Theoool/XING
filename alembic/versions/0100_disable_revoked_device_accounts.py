"""撤销设备时同步停用绑定账号，清理历史脏状态。

账号行保留用于历史发布追溯，但状态改为 DISABLED，避免前端把它当成可选账号。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0100_disable_revoked_accounts"
down_revision: str | None = "0099_browser_publishing_p2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE platform_accounts AS pa
           SET status = 'DISABLED'
          FROM browser_devices AS bd
         WHERE pa.device_id = bd.id
           AND bd.status = 'REVOKED'
           AND pa.status <> 'DISABLED'
        """
    )


def downgrade() -> None:
    # 数据修复不可逆：无法判断哪些 DISABLED 是手动停用还是随撤销设备产生。
    pass
