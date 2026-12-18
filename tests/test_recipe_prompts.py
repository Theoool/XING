"""代码化配方提示词的契约：builder 解析、版本、关键约束。"""

from __future__ import annotations

import pytest

from xing.core.dev_identity import ensure_dev_identity
from xing.prompts.recipes import render_prompt
from xing.recipes.runtime import resolve_recipe


@pytest.mark.parametrize(
    ("builder", "version", "needles"),
    [
        ("variant.post", 4, ("差异契约", "INPUT.voice", "300 字")),
        ("variant.note", 2, ("差异契约", "INPUT.voice", "items 3~6 条")),
        ("variant.script", 2, ("差异契约", "INPUT.voice", "4~8 个镜头")),
        ("variant.summary", 2, ("中性", "bullets 3~5 条", "220 字")),
        ("style.humanize", 3, ("INPUT.voice", "slop_scan", "plan")),
    ],
)
def test_builders_render_the_expected_constraints(builder, version, needles) -> None:
    prompt = render_prompt(builder, version=version)
    assert isinstance(prompt, str) and prompt.strip()
    for needle in needles:
        assert needle in prompt, f"{builder} v{version} 缺少约束：{needle}"


def test_unknown_builder_or_version_fails_loudly() -> None:
    with pytest.raises(KeyError):
        render_prompt("not.a.builder", version=1)
    with pytest.raises(KeyError):
        render_prompt("variant.post", version=1)


async def test_resolve_recipe_expands_code_prompt(client) -> None:
    """版本行里只有 builder 指针；resolve_recipe 按版本渲染出正文。"""
    identity = await ensure_dev_identity()
    assert identity is not None
    resolved = await resolve_recipe(
        workspace_id=identity.workspace_id, key="variant.post"
    )
    assert resolved.version == 4
    prompt = resolved.prompt_fragments["generate"]
    assert "差异契约" in prompt
    assert "INPUT.voice" in prompt
    assert "facts_used" in prompt


async def test_migration_points_variants_at_code_prompts(client) -> None:
    """0102 迁移：新版本都只存 builder 指针，不再把提示词抄进数据库。"""
    identity = await ensure_dev_identity()
    assert identity is not None
    resolved = await resolve_recipe(
        workspace_id=identity.workspace_id, key="style.humanize"
    )
    assert resolved.version == 3
    assert "INPUT.voice" in resolved.prompt_fragments["generate"]
