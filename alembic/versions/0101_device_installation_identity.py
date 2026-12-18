"""为浏览器设备增加稳定的本机安装标识。

同一台电脑重复配对时复用原设备行与绑定账号，不再为每次配对码创建新设备。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0101_device_identity"
down_revision: str | None = "0100_disable_revoked_accounts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE browser_devices
            ADD COLUMN installation_id text,
            ADD CONSTRAINT browser_devices_installation_id_check
                CHECK (
                    installation_id IS NULL
                    OR installation_id ~ '^[A-Za-z0-9_-]{8,80}$'
                )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX browser_devices_workspace_installation_unique "
        "ON browser_devices (workspace_id, installation_id) "
        "WHERE installation_id IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS browser_devices_workspace_installation_unique")
    op.execute(
        "ALTER TABLE browser_devices "
        "DROP CONSTRAINT IF EXISTS browser_devices_installation_id_check"
    )
    op.execute("ALTER TABLE browser_devices DROP COLUMN IF EXISTS installation_id")
