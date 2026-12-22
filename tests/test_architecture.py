"""Architecture boundary gate (same checker as CI)."""

from __future__ import annotations

import runpy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_CHECKER = runpy.run_path(str(ROOT / "scripts" / "dev" / "check_architecture.py"))


def test_no_new_architecture_boundary_violations() -> None:
    current = set(_CHECKER["collect_violations"]())
    baseline = _CHECKER["load_baseline"]()
    new = sorted(current - baseline)
    assert not new, "新增架构越层依赖（先修代码，不要加大 baseline）:\n" + "\n".join(new)


def test_raw_session_commit_is_gone() -> None:
    current = set(_CHECKER["collect_violations"]())
    raw_commits = sorted(
        item for item in current if item.endswith("::transaction::raw_commit")
    )
    message = "session.commit() 必须由 session context 或 commit_phase() 管理:\n"
    assert not raw_commits, message + "\n".join(raw_commits)
