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
    # 只认命令位置的 TRUNCATE，避免把 REVOKE ... TRUNCATE ON table 当清表。
    ("清表", re.compile(r"(?:^|[;\n])\s*TRUNCATE\b", re.I)),
)
_ADD_COLUMN_SQL = re.compile(
    r"\bALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?"
    r'([A-Za-z_"][\w.$"]*)\s+ADD\s+(?:COLUMN\s+)?(?:IF\s+NOT\s+EXISTS\s+)?'
    r'(?!CONSTRAINT\b)([A-Za-z_"][\w$"]*)',
    re.I | re.S,
)
_SET_NOT_NULL_SQL = re.compile(
    r"\bALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?"
    r'([A-Za-z_"][\w.$"]*)\s+ALTER\s+COLUMN\s+([A-Za-z_"][\w$"]*)\s+'
    r"SET\s+NOT\s+NULL",
    re.I | re.S,
)
_DIRECT_CALLS = {
    "drop_table": "删表",
    "drop_column": "删列",
    "rename_table": "表重命名",
    "truncate_table": "清表",
}
_KEYWORD_FINDINGS = {"列重命名", "改列类型", "加非空约束"}
_FINDING_LABELS = set(_DIRECT_CALLS.values()) | _KEYWORD_FINDINGS


class MigrationSafetyError(RuntimeError):
    """无法确定待检查的迁移集合时抛出，禁止静默放行。"""


def _run_git(args: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        raise MigrationSafetyError(f"无法执行 git：{exc}") from exc


def _git_changed(base: str | None) -> list[Path]:
    ref = base or "origin/main"
    verify = _run_git(["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"])
    if verify.returncode != 0:
        raise MigrationSafetyError(
            f"无法解析迁移检查基线 {ref!r}。请先获取完整历史（例如 git fetch origin main），"
            "或显式传入 --base <ref>；本地也可直接列出要检查的迁移文件。"
        )
    changed = _run_git(["diff", "--name-only", "--diff-filter=AM", ref, "--", "alembic/versions"])
    if changed.returncode != 0:
        detail = (changed.stderr or changed.stdout).strip()
        raise MigrationSafetyError(f"无法计算相对 {ref!r} 的迁移变更：{detail}")
    out = changed.stdout
    untracked_result = _run_git(
        ["ls-files", "--others", "--exclude-standard", "--", "alembic/versions"]
    )
    if untracked_result.returncode != 0:
        detail = (untracked_result.stderr or untracked_result.stdout).strip()
        raise MigrationSafetyError(f"无法列出未跟踪迁移文件：{detail}")
    untracked = untracked_result.stdout
    names = sorted({line.strip() for line in (out + "\n" + untracked).splitlines() if line.strip()})
    return [ROOT / name for name in names if name.endswith(".py")]


def _normal_identifier(value: str) -> str:
    """把 ``public."Table"`` 归一成小写裸标识符，供 ADD/SET NOT NULL 配对。"""
    parts = [part.strip('"').lower() for part in value.split(".")]
    return parts[-1] if parts else value.lower()


def _constant_str(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _added_columns(node: ast.FunctionDef) -> set[tuple[str, str]]:
    """收集同一 upgrade 中新建的列，用于排除新列 SET NOT NULL 的误报。"""
    added: set[tuple[str, str]] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Constant) and isinstance(child.value, str):
            for match in _ADD_COLUMN_SQL.finditer(child.value):
                added.add(
                    (
                        _normal_identifier(match.group(1)),
                        _normal_identifier(match.group(2)),
                    )
                )
        if not isinstance(child, ast.Call):
            continue
        fn = child.func
        name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", "")
        if name != "add_column" or len(child.args) < 2:
            continue
        table = _constant_str(child.args[0])
        column_node = child.args[1]
        column: str | None = None
        if isinstance(column_node, ast.Call) and column_node.args:
            column = _constant_str(column_node.args[0])
        else:
            column = _constant_str(column_node)
        if table and column:
            added.add((_normal_identifier(table), _normal_identifier(column)))
    return added


def _upgrade_strings(node: ast.FunctionDef, added_columns: set[tuple[str, str]]) -> list[str]:
    values: list[str] = []
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            fn = child.func
            name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", "")
            if name in _DIRECT_CALLS:
                values.append(_DIRECT_CALLS[name])
            if name == "alter_column":
                table = _constant_str(child.args[0]) if len(child.args) > 0 else None
                column = _constant_str(child.args[1]) if len(child.args) > 1 else None
                column_is_new = bool(
                    table
                    and column
                    and (_normal_identifier(table), _normal_identifier(column)) in added_columns
                )
                for keyword in child.keywords:
                    if keyword.arg == "new_column_name":
                        values.append("列重命名")
                    elif keyword.arg == "type_":
                        values.append("改列类型")
                    elif (
                        keyword.arg == "nullable"
                        and isinstance(keyword.value, ast.Constant)
                        and keyword.value.value is False
                        and not column_is_new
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
    added_columns = _added_columns(upgrade)
    findings: list[str] = []
    seen: set[str] = set()
    for value in _upgrade_strings(upgrade, added_columns):
        # 直接调用 op.drop_table 等由 _upgrade_strings 写入中文标签。
        if value in _FINDING_LABELS:
            if value not in seen:
                seen.add(value)
                findings.append(value)
            continue
        for match in _SET_NOT_NULL_SQL.finditer(value):
            key = (_normal_identifier(match.group(1)), _normal_identifier(match.group(2)))
            if key not in added_columns and "加非空约束" not in seen:
                seen.add("加非空约束")
                findings.append("加非空约束")
                break
        for label, pattern in _SQL_PATTERNS:
            if label not in seen and pattern.search(value):
                seen.add(label)
                findings.append(label)
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="*", help="显式指定迁移文件；省略时检查相对 base 的新增迁移")
    parser.add_argument(
        "--base", default=None, help="git 基线（默认 origin/main；不存在则直接失败）"
    )
    args = parser.parse_args(argv)
    try:
        files = [Path(item) for item in args.files] if args.files else _git_changed(args.base)
    except MigrationSafetyError as exc:
        print(f"Migration safety check FAILED: {exc}", file=sys.stderr)
        return 1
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
