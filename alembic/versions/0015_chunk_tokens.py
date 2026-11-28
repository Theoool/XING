"""切片的全文索引改用应用侧分词的结果，而不是让 PG 按标点硬切。

W3/W4 建的 ``tsv`` 是 ``to_tsvector('simple', content)``。``simple`` 的规则是
「按非字母数字字符切开」，中文只有标点能断开它 —— 实测：

    to_tsvector('simple','定价不是成本加成，用户在比较')
    -> '定价不是成本加成':1 '用户在比较':2

两个分句各成一个词元。搜「定价」命中 0 条，除非把整句原样敲进去。全文那一路
因此等于不存在，RRF 融合里它只会贡献噪声。

修法不是换 PG 配置（``zhparser`` 要在 DB 镜像里编译 SCWS），而是在应用侧把
正文切好、用空格连起来存进 ``content_tokens``，让 ``simple`` 像处理英文那样
按空格切出独立的词元：

    to_tsvector('simple','定价 不是 成本 加成 用户 在 比较')
    -> '加成':4 '定价':1 '成本':3 ...

## 为什么 tsv 仍用 generated column

``content_tokens`` 是**写死在插值里的输入**，``tsv`` 是它的纯函数。仍然没有
任何一条路径能让「正文变了而 tsv 不变」—— 变的只是表达式的自变量。用触发器
维护会多一种「忘了更新」的故障模式，而这条不变性正是 W3 注释里承诺的东西。

## 为什么 content_tokens 可空

迁移跑的时候库里可能已经有切片（W4 索引过的文档）。那时还没有分词结果，只能
留 NULL；``coalesce`` 让这些行退回 W4 的行为（按标点整句匹配）—— 比让迁移
失败好，也比假装它们已经分词了诚实。新写入的切片一律非空。想把这些老行变好，
重跑一次 ``embed_knowledge`` 即可：它先删后插，会补上 ``content_tokens``。
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0015_chunk_tokens"
down_revision: str | None = "0014_knowledge"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE knowledge_chunks
            ADD COLUMN content_tokens text
        """
    )
    op.execute(
        "COMMENT ON COLUMN knowledge_chunks.content_tokens IS "
        "'Whitespace-joined tokens from the app-side segmenter. NULL on rows indexed "
        "before 0015; the tsvector falls back to the raw content for those.'"
    )

    # 表达式变了，PG 不允许原地改 generated column —— 只能删了重加。
    # 旧 tsv 上的 GIN 索引会随列一起被删，所以下面要重建。
    op.execute("ALTER TABLE knowledge_chunks DROP COLUMN tsv")
    op.execute(
        """
        ALTER TABLE knowledge_chunks
            ADD COLUMN tsv tsvector
            GENERATED ALWAYS AS (
                to_tsvector('simple', coalesce(content_tokens, content))
            ) STORED
        """
    )
    op.execute(
        "COMMENT ON COLUMN knowledge_chunks.tsv IS "
        "'Generated from content_tokens (app-side segmentation) so that simple config "
        "sees one Chinese word per token instead of one sentence.'"
    )
    op.execute("CREATE INDEX knowledge_chunks_tsv_idx ON knowledge_chunks USING gin (tsv)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS knowledge_chunks_tsv_idx")
    op.execute("ALTER TABLE knowledge_chunks DROP COLUMN tsv")
    op.execute(
        """
        ALTER TABLE knowledge_chunks
            ADD COLUMN tsv tsvector
            GENERATED ALWAYS AS (to_tsvector('simple', content)) STORED
        """
    )
    op.execute(
        "COMMENT ON COLUMN knowledge_chunks.tsv IS "
        "'Generated, not trigger-maintained: no path exists where content changes "
        "and tsv does not.'"
    )
    op.execute("CREATE INDEX knowledge_chunks_tsv_idx ON knowledge_chunks USING gin (tsv)")
    op.execute("ALTER TABLE knowledge_chunks DROP COLUMN content_tokens")
