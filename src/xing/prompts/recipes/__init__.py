"""Recipe 提示词的代码化版本。

``recipe_versions.prompt_fragments`` 不再抄整段提示词，只存一个指针::

    {"builder": "variant.post"}

运行时 ``xing.recipes.runtime.resolve_recipe`` 按 ``builder`` 找到这里对应的
模块，用版本号取正文（``build(version)``）。好处：

- 提示词和 schema / 代码在同一个 PR 里评审，``git diff`` 看得到改了什么；
- 旧版本正文不会再被迁移文件「顺手」改写；
- 单测可以直接断言提示词，不必起数据库。
"""

from __future__ import annotations

from importlib import import_module

#: builder 名 → 模块路径。模块提供 ``build(version: int) -> str``。
_BUILDERS: dict[str, str] = {
    "style.humanize": "xing.prompts.recipes.style_humanize",
    "variant.note": "xing.prompts.recipes.variant_note",
    "variant.post": "xing.prompts.recipes.variant_post",
    "variant.script": "xing.prompts.recipes.variant_script",
    "variant.summary": "xing.prompts.recipes.variant_summary",
    "viral.angle": "xing.prompts.recipes.viral_angle",
    "viral.draft": "xing.prompts.recipes.viral_draft",
}


def render_prompt(builder: str, *, version: int) -> str:
    """按 builder 名与版本号渲染提示词正文。"""
    module_path = _BUILDERS.get(builder)
    if module_path is None:
        raise KeyError(f"未知的配方提示词 builder: {builder}")
    module = import_module(module_path)
    return str(module.build(version))


__all__ = ["render_prompt"]
