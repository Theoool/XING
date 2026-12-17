"""破坏性迁移的滚动升级保护。"""

from __future__ import annotations

from pathlib import Path

from scripts.dev import check_migration_safety as safety

_SAFE = """from alembic import op


def upgrade() -> None:
    op.create_table("widgets")


def downgrade() -> None:
    op.drop_table("widgets")
"""

_RENAME = """from alembic import op


def upgrade() -> None:
    op.execute("ALTER TABLE skills RENAME TO recipes")


def downgrade() -> None:
    pass
"""


def test_drop_table_in_downgrade_is_not_treated_as_upgrade_risk(tmp_path: Path) -> None:
    path = tmp_path / "safe.py"
    path.write_text(_SAFE, encoding="utf-8")
    assert safety.inspect_file(path) == []


def test_rename_table_requires_contract_marker(tmp_path: Path) -> None:
    path = tmp_path / "rename.py"
    path.write_text(_RENAME, encoding="utf-8")
    assert "表重命名" in safety.inspect_file(path)
    assert safety.main([str(path)]) == 1

    path.write_text(f"# {safety.ALLOW_MARKER}\n" + _RENAME, encoding="utf-8")
    assert safety.inspect_file(path) == []
    assert safety.main([str(path)]) == 0


def test_direct_drop_column_call_is_flagged(tmp_path: Path) -> None:
    path = tmp_path / "drop.py"
    path.write_text(
        "from alembic import op\n\ndef upgrade():\n    op.drop_column('topics', 'legacy')\n",
        encoding="utf-8",
    )
    assert "删列" in safety.inspect_file(path)


def test_alter_column_keywords_are_flagged(tmp_path: Path) -> None:
    path = tmp_path / "alter.py"
    path.write_text(
        "from alembic import op\n\ndef upgrade():\n"
        "    op.alter_column('topics', 'title', new_column_name='name')\n",
        encoding="utf-8",
    )
    assert "列重命名" in safety.inspect_file(path)
