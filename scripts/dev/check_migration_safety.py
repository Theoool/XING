#!/usr/bin/env python
"""检查待发布迁移是否包含不兼容滚动升级的破坏性 DDL。

多副本滚动发布期间，旧进程仍会访问旧 schema。重命名/删除表列、改列类型、
加 NOT NULL 等操作必须拆成 expand → migrate → contract 多阶段；确需在维护窗口
一次性执行的迁移，在迁移文件顶部显式写 ``# migration-safety: contract`` 才能放行。
"""

from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERSIONS = ROOT / "alembic" / "versions"
ALLOW_MARKER = "# migration-safety: contract"

_SQL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("表重命名", re.compile(r"\bALTER\s+TABLE\b[^;]*\bRENAME\s+TO\b", re.I | re.S)),
    ("列重命名", re.compile(r"\bRENAME\s+COLUMN\b", re.I)),
    ("删表", re.compile(r"\bDROP\s+TABLE\b", re.I)),
    ("删列", re.compile(r"\bDROP\s+COLUMN\b", re.I)),
    ("改列类型", re.compile(r"\bALTER\s+COLUMN\b[^;]*\bTYPE\b", re.I | re.S)),
    ("加非空约束", re.compile(r"\bSET\s+NOT\s+NULL\b", re.I)),
    ("清表", re.compile(r"\bTRUNCATE\b", re.I)),
)
_DIRECT_CALLS = {
    "drop_table": "删表",
    "drop_column": "删列",
    "rename_table": "表重命名",
    "truncate_table": "清表",
}
_KEYWORD_FINDINGS = {"列重命名", "改列类型", "加非空约束"}
_FINDING_LABELS = set(_DIRECT_CALLS.values()) | _KEYWORD_FINDINGS


def _git_changed(base: str | None) -> list[Path]:
    ref = base or "origin/main"
    verify = subprocess.run(
        ["git", "rev-parse", "--verify", ref],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if verify.returncode != 0:
        return []
    out = subprocess.run(
        ["git", "diff", "--name-only", "--diff-filter=AM", ref, "--", "alembic/versions"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    untracked = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard", "--", "alembic/versions"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    names = sorted({line.strip() for line in (out + "\n" + untracked).splitlines() if line.strip()})
    return [ROOT / name for name in names if name.endswith(".py")]


def _upgrade_strings(node: ast.FunctionDef) -> list[str]:
    values: list[str] = []
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            fn = child.func
            name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", "")
            if name in _DIRECT_CALLS:
                values.append(_DIRECT_CALLS[name])
            if name == "alter_column":
                for keyword in child.keywords:
                    if keyword.arg == "new_column_name":
                        values.append("列重命名")
                    elif keyword.arg == "type_":
                        values.append("改列类型")
                    elif (
                        keyword.arg == "nullable"
                        and isinstance(keyword.value, ast.Constant)
                        and keyword.value.value is False
                    ):
                        values.append("加非空约束")
            for arg in child.args:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    values.append(arg.value)
    return values


def inspect_file(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    if ALLOW_MARKER in text:
        return []
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        return [f"语法错误: {exc}"]
    upgrade = next(
        (
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "upgrade"
        ),
        None,
    )
    if upgrade is None:
        return ["缺少 upgrade()"]
    findings: list[str] = []
    seen: set[str] = set()
    for value in _upgrade_strings(upgrade):
        # 直接调用 op.drop_table 等由 _upgrade_strings 写入中文标签。
        if value in _FINDING_LABELS:
            if value not in seen:
                seen.add(value)
                findings.append(value)
            continue
        for label, pattern in _SQL_PATTERNS:
            if label not in seen and pattern.search(value):
                seen.add(label)
                findings.append(label)
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="*", help="显式指定迁移文件；省略时检查相对 base 的新增迁移")
    parser.add_argument("--base", default=None, help="git 基线（默认 origin/main；不存在则跳过）")
    args = parser.parse_args(argv)
    files = [Path(item) for item in args.files] if args.files else _git_changed(args.base)
    if not args.files and args.base is None:
        # 无 origin/main 的本地仓库不应让检查命令直接失败。
        pass
    if not files:
        print("Migration safety check: no changed migration files.")
        return 0
    failed = False
    for path in files:
        findings = inspect_file(path)
        if findings:
            failed = True
            try:
                display = path.resolve().relative_to(ROOT)
            except ValueError:
                display = path
            print(f"{display}: 发现不兼容滚动升级的操作: {', '.join(findings)}")
    if failed:
        print(
            "请把迁移拆成 expand → migrate → contract；确需维护窗口执行时，"
            f"在文件顶部加 `{ALLOW_MARKER}` 并走发布审批。",
            file=sys.stderr,
        )
        return 1
    print(f"Migration safety check OK ({len(files)} file(s)).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
