"""knowledge_items 支持「只挂内容资产」的原子

Revision ID: 0024_atoms_source_asset
Revises: 0023_query_records
Create Date: 2026-12-03

## 为什么原子要有第二个来源

``knowledge_items`` 现在的语义是「从导入的资料里读出来的东西」，``asset_id``
指向 ``knowledge_assets``（上传的文件/粘贴的文本）。但洞察引擎要挖的恰恰是
**你自己写过的东西** —— 立场、反复出现的主题、说了一半的缺口，都在 ``contents``
里，不在别人写的资料里。

于是原子有了两个可能的来源，且**只能有一个**：

- ``asset_id`` → ``knowledge_assets``：从导入资料抽出来的
- ``source_asset_id`` → ``contents``：从自己写的内容里抽出来的

两个都可空，但必须**恰好有一个**（``knowledge_items_source_check`` 用 XOR）：
一条原子说不清「我是从哪读出来的」不该存在；说成两个出处也会让检索取的显示名
（知识资产文件名）和版本号（内容的版本）对不上。

## 为什么 source_version_number 在有 source_asset_id 时必填

``content_versions`` 是不可变的，每次改稿新增一版。原子的 ``evidence_quote``
要能被机检回原文，就必须钉住「哪一版」。不记版本号的话，作者改一次稿，
库里所有原子都变成「引用了某段可能存在、也可能已被删掉的文字」，而且不会报错 ——
这正是 F1-09「quote 非原文子串即丢弃」唯一依赖的东西。

## 为什么现在加 evidence_quote

PRD F1-09 要求「每条原子必带 quote」。第一版想省掉这一列（把 ``body`` 当 quote），
但 H1 的 24 条原子里，压缩后的陈述和原文句子是两回事：`body` 是「日工时只降 2%，
IM 涨 145%」，quote 是「员工每日工时平均只减少了2%」。省掉 quote 等于把
「可机检」降级成「抽取时检一次就再也查不了」，界面也无法点回原句。

对现有数据无影响：从导入资料生成的条目 ``body`` 本身就是原文，``evidence_quote``
留 NULL 表示「不需要另存引文」。

## 为什么 knowledge_chunks.asset_id 也要改可空

原子要参与检索，就得有切片；切片挂不上 ``knowledge_assets`` 就只能为空。
不改这一列，内容原子只能「写进库但永远检索不到」—— 而检索 SQL 里
``JOIN knowledge_assets`` 是 INNER JOIN，会**静默丢掉**这些行，
表现为「检索一切正常，就是搜不到」。所以这一列必须一起改。

## downgrade 是有损的

旧模型里不存在「没有 knowledge_asset 的原子/切片」。回滚时只能删掉它们，
否则 ``SET NOT NULL`` 必然失败。这是模型本身的限制，不是实现偷懒；
需要保留数据时应当先导出，而不是指望 downgrade。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0024_atoms_source_asset"
down_revision: str | None = "0023_query_records"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ---- knowledge_items：两个来源，二选一 ----
    op.alter_column("knowledge_items", "asset_id", nullable=True)

    op.add_column("knowledge_items", sa.Column("source_asset_id", sa.Uuid(), nullable=True))
    op.add_column(
        "knowledge_items", sa.Column("source_version_number", sa.Integer(), nullable=True)
    )
    op.add_column("knowledge_items", sa.Column("extraction_run_id", sa.Uuid(), nullable=True))
    op.add_column("knowledge_items", sa.Column("evidence_quote", sa.Text(), nullable=True))

    op.create_foreign_key(
        "knowledge_items_source_asset_id_fkey",
        "knowledge_items",
        "contents",
        ["source_asset_id"],
        ["id"],
        ondelete="CASCADE",
    )
    # 外键不自动建索引；按源资产取原子（信号挖掘的主要读法）会全表扫。
    op.create_index(
        "idx_knowledge_items_source_asset", "knowledge_items", ["source_asset_id"]
    )

    # 用原生 SQL 建 CHECK，不走 op.create_check_constraint：后者会套一遍
    # ``Base.metadata`` 的命名约定，把 ``knowledge_items_source_check``
    # 变成 ``ck_knowledge_items_knowledge_items_source_check`` —— 与存量表的
    # 命名风格（``knowledge_items_kind_check``）不一致，也不方便按名字 drop。
    # 用 XOR 而不是「至少一个非空」：两个都有值时，检索按 knowledge_asset 取
    # 显示名、版本号却指向内容，来源会自相矛盾。原子只有一个出处。
    op.execute(
        "ALTER TABLE knowledge_items ADD CONSTRAINT knowledge_items_source_check "
        "CHECK ((asset_id IS NULL) <> (source_asset_id IS NULL))"
    )
    op.execute(
        "ALTER TABLE knowledge_items ADD CONSTRAINT knowledge_items_source_version_check "
        "CHECK (source_asset_id IS NULL OR source_version_number IS NOT NULL)"
    )

    op.execute(
        "COMMENT ON COLUMN knowledge_items.source_asset_id IS "
        "'Atom extracted from a content the user wrote. Exclusive with asset_id.'"
    )
    op.execute(
        "COMMENT ON COLUMN knowledge_items.source_version_number IS "
        "'Immutable content_versions.version_number this atom quotes. Required with "
        "source_asset_id.'"
    )
    op.execute(
        "COMMENT ON COLUMN knowledge_items.evidence_quote IS "
        "'Verbatim span from the source. NULL when body is already the source text.'"
    )
    op.execute(
        "COMMENT ON COLUMN knowledge_items.extraction_run_id IS "
        "'Groups atoms from one extraction run. Plain uuid until skill_runs exists.'"
    )

    # ---- knowledge_chunks：内容原子的切片挂不上 knowledge_assets ----
    op.alter_column("knowledge_chunks", "asset_id", nullable=True)
    op.execute(
        "COMMENT ON COLUMN knowledge_chunks.asset_id IS "
        "'NULL for chunks of atoms extracted from contents; the owning item carries "
        "source_asset_id instead.'"
    )


def downgrade() -> None:
    op.execute("COMMENT ON COLUMN knowledge_chunks.asset_id IS NULL")
    # 先删掉旧模型里不可能存在的行，否则 SET NOT NULL 会失败。
    op.execute("DELETE FROM knowledge_chunks WHERE asset_id IS NULL")
    op.alter_column("knowledge_chunks", "asset_id", nullable=False)

    # 同 upgrade：原生 SQL，避免 drop_constraint 再套一遍命名约定。
    op.execute("ALTER TABLE knowledge_items DROP CONSTRAINT knowledge_items_source_version_check")
    op.execute("ALTER TABLE knowledge_items DROP CONSTRAINT knowledge_items_source_check")
    op.execute("DELETE FROM knowledge_items WHERE asset_id IS NULL")
    op.drop_index("idx_knowledge_items_source_asset", table_name="knowledge_items")
    op.drop_constraint(
        "knowledge_items_source_asset_id_fkey", "knowledge_items", type_="foreignkey"
    )
    op.drop_column("knowledge_items", "evidence_quote")
    op.drop_column("knowledge_items", "extraction_run_id")
    op.drop_column("knowledge_items", "source_version_number")
    op.drop_column("knowledge_items", "source_asset_id")
    op.alter_column("knowledge_items", "asset_id", nullable=False)

    op.execute("COMMENT ON COLUMN knowledge_items.asset_id IS NULL")
