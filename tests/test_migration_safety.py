"""破坏性迁移的滚动升级保护。"""

from __future__ import annotations

import subprocess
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


def test_unresolvable_base_ref_fails_closed(monkeypatch, capsys) -> None:
    """无法确定基线时必须失败，不能把“查不到”当成“没有迁移变更”。"""

    def fake_git(args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 1, "", "fatal: needed single revision")

    monkeypatch.setattr(safety, "_run_git", fake_git)
    code = safety.main(["--base", "refs/heads/definitely-missing-base"])

    captured = capsys.readouterr()
    assert code == 1
    assert "无法解析迁移检查基线" in captured.err


def test_set_not_null_on_column_added_in_same_upgrade_is_safe(tmp_path: Path) -> None:
    path = tmp_path / "new_column.py"
    path.write_text(
        "from alembic import op\n\ndef upgrade():\n"
        "    op.execute('ALTER TABLE rss_sources ADD COLUMN feed_id uuid')\n"
        "    op.execute('UPDATE rss_sources SET feed_id = id WHERE feed_id IS NULL')\n"
        "    op.execute('ALTER TABLE rss_sources ALTER COLUMN feed_id SET NOT NULL')\n",
        encoding="utf-8",
    )
    assert safety.inspect_file(path) == []


def test_set_not_null_on_existing_column_is_flagged(tmp_path: Path) -> None:
    path = tmp_path / "existing_column.py"
    path.write_text(
        "from alembic import op\n\ndef upgrade():\n"
        "    op.execute('ALTER TABLE rss_sources ALTER COLUMN url SET NOT NULL')\n",
        encoding="utf-8",
    )
    assert safety.inspect_file(path) == ["加非空约束"]


def test_truncate_privilege_is_not_treated_as_truncate_table(tmp_path: Path) -> None:
    path = tmp_path / "revoke.py"
    path.write_text(
        "from alembic import op\n\ndef upgrade():\n"
        "    op.execute('REVOKE DELETE, TRUNCATE ON rss_feeds FROM xing_app')\n",
        encoding="utf-8",
    )
    assert safety.inspect_file(path) == []

    path.write_text(
        "from alembic import op\n\ndef upgrade():\n    op.execute('TRUNCATE TABLE rss_feeds')\n",
        encoding="utf-8",
    )
    assert safety.inspect_file(path) == ["清表"]


def test_destructive_upgrade_fails_when_checked_as_explicit_file(tmp_path: Path) -> None:
    path = tmp_path / "drop.py"
    path.write_text(
        "from alembic import op\n\ndef upgrade():\n    op.drop_column('topics', 'legacy')\n",
        encoding="utf-8",
    )
    assert safety.main([str(path)]) == 1
