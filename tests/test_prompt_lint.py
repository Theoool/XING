"""prompt 文本 lint：结构化输出靠 Pydantic schema，提示词里不得再写 JSON 示例。

规范 §15 / §18：形状只定义一次。扫描 ``src/xing/prompts`` 与 worker / editorial
里的提示词模块，只要提示词字符串出现 ``{"字段": ...}`` 这类 JSON 对象示例就失败。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROMPT_DIRS = (ROOT / "src" / "xing" / "prompts",)
PROMPT_FILES = (
    ROOT / "src" / "xing" / "worker" / "graph_expander_prompts.py",
    ROOT / "src" / "xing" / "worker" / "graph_illustrator_prompts.py",
    ROOT / "src" / "xing" / "worker" / "graph_deepener_support.py",
    ROOT / "src" / "xing" / "editorial" / "managing_editor.py",
)
_JSON_EXAMPLE = re.compile(r'\{\s*"[A-Za-z_][A-Za-z0-9_]*"\s*:')


def _docstring_ids(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                ids.add(id(body[0].value))
    return ids


def _string_constants(path: Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    skip = _docstring_ids(tree)
    return [
        (node.lineno, node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip
    ]


def test_prompt_text_has_no_json_example() -> None:
    paths = [p for directory in PROMPT_DIRS for p in sorted(directory.rglob("*.py"))]
    paths += [p for p in PROMPT_FILES if p.exists()]
    hits: list[str] = []
    for path in paths:
        for lineno, text in _string_constants(path):
            if _JSON_EXAMPLE.search(text):
                hits.append(f"{path.relative_to(ROOT)}:{lineno}")
    assert not hits, "提示词里出现 JSON 示例（形状应交给 Pydantic schema）：\n" + "\n".join(hits)
