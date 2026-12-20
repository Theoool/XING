"""LangGraph 账本列：``llm_calls`` 增加 output_mode / prompt 版本 / schema 指纹。

四列服务于两件事，都是规范 §8 / §5 要求的可观测指标：

- ``output_mode``：结构化输出实际命中的档位（``json_schema`` / ``function_calling``
  / ``json_mode`` / ``text``）。``schema_fallback_rate = output_mode != json_schema``
  的占比，看板直接读它。为空 = LangGraph 之前的旧运行时写的行，不参与统计。
- ``prompt_id`` / ``prompt_version``：这次调用是哪一版提示词产生的。没有它，
  「改了 prompt 之后指标掉了」永远答不上来是改了哪一版。
- ``schema_id`` / ``schema_hash``：输出契约的类名 + JSON Schema 指纹。改 schema
  就是改这一列，同一 prompt 下的两种契约不会混成一份数据。

全部可空：滚动升级期间旧进程仍在写 ``llm_calls``（INSERT 不带这些列），
加 NOT NULL 会让它直接写失败。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0107_langgraph_ledger_columns"
down_revision: str | None = "0106_author_tracking"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHECK_NAME = "llm_calls_output_mode_check"
_CHECK_SQL = (
    "output_mode IS NULL OR output_mode IN "
    "('json_schema','function_calling','json_mode','text')"
)


def upgrade() -> None:
    op.add_column("llm_calls", sa.Column("output_mode", sa.Text(), nullable=True))
    op.add_column("llm_calls", sa.Column("prompt_id", sa.Text(), nullable=True))
    op.add_column("llm_calls", sa.Column("prompt_version", sa.Text(), nullable=True))
    op.add_column("llm_calls", sa.Column("schema_id", sa.Text(), nullable=True))
    op.add_column("llm_calls", sa.Column("schema_hash", sa.Text(), nullable=True))
    # 合法取值由 CHECK 兜住：看板按这四个值分组，多一个拼写错误就是多一档。
    op.create_check_constraint(_CHECK_NAME, "llm_calls", _CHECK_SQL)


def downgrade() -> None:
    op.drop_constraint(_CHECK_NAME, "llm_calls", type_="check")
    op.drop_column("llm_calls", "schema_hash")
    op.drop_column("llm_calls", "schema_id")
    op.drop_column("llm_calls", "prompt_version")
    op.drop_column("llm_calls", "prompt_id")
    op.drop_column("llm_calls", "output_mode")
