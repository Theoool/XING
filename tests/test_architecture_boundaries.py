"""架构边界与文件体量 ratchet。

这些断言故意只扫源码结构，不跑数据库：任何 PR 合并前都能在几秒内证明
分层方向没有反转、巨型文件没有继续长大。
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = Path(__file__).with_name("file_size_baseline.json")

FORBIDDEN_IMPORTS: dict[str, set[str]] = {
    "services": {"api", "main"},
    "schemas": {"services", "api", "worker"},
    "models": {"services", "api", "worker"},
    "worker": {"api"},
}

STRICT_LINE_BUDGETS: dict[str, int] = {
    "src/xing/services/creative_service.py": 150,
    "src/xing/services/workflow_service.py": 150,
    "desktop/src/views/LibraryView.vue": 550,
    "desktop/src/views/DiscoverView.vue": 600,
    "desktop/src/api/index.ts": 60,
}


def _python_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    return modules


def test_layer_imports_point_inward() -> None:
    violations: list[str] = []
    for layer, forbidden in FORBIDDEN_IMPORTS.items():
        for path in sorted((ROOT / "src" / "xing" / layer).rglob("*.py")):
            for module in _python_imports(path):
                parts = module.split(".")
                if len(parts) > 1 and parts[0] == "xing" and parts[1] in forbidden:
                    violations.append(f"{path.relative_to(ROOT)} imports {module}")
    assert not violations, "分层依赖反转：\n" + "\n".join(violations)


def test_large_services_are_thin_compatibility_facades() -> None:
    for relative in (
        "src/xing/services/creative_service.py",
        "src/xing/services/workflow_service.py",
    ):
        tree = ast.parse((ROOT / relative).read_text(encoding="utf-8-sig"))
        functions = [
            node.name
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        assert not functions, f"{relative} 仍包含实现函数：{functions}"


def test_frontend_api_index_is_only_a_facade() -> None:
    text = (ROOT / "desktop/src/api/index.ts").read_text(encoding="utf-8")
    assert "function " not in text
    assert "from './index/" in text


def test_file_sizes_ratchet_cannot_grow() -> None:
    baseline: dict[str, int] = json.loads(BASELINE.read_text(encoding="utf-8"))
    failures: list[str] = []
    for base, suffixes in (
        (ROOT / "src/xing", {".py"}),
        (ROOT / "desktop/src", {".ts", ".vue"}),
    ):
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.suffix not in suffixes or ".test." in path.name:
                continue
            relative = path.relative_to(ROOT).as_posix()
            lines = len(path.read_text(encoding="utf-8-sig").splitlines())
            limit = STRICT_LINE_BUDGETS.get(relative)
            if limit is None:
                limit = baseline.get(relative, 600 if path.suffix == ".vue" else 800)
            if lines > limit:
                failures.append(
                    f"{relative}: {lines} 行，超过预算 {limit}；请拆分模块，不要把 ratchet 向上调"
                )
    assert not failures, "\n".join(failures)
