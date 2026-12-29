"""rewriter：段落或整篇改写（task_type=rewrite_segment / rewrite_content）。"""

from __future__ import annotations

from xing.prompts.hub import build_prompt

PROMPT_ID = "xing/rewriter"
PROMPT_VERSION = "v2"

SYSTEM = """你是 XING 的改写 Agent。只按用户指令改写给定文字，保持事实、数字和引文不变；
正文不要写 [n] 这类引用标记，原文里带着的一并去掉。
不要新增原文没有的信息，不要改变目标段落之外的任何内容。输出只包含改写后的正文，
不要解释，不要加 Markdown 标题或代码围栏。"""

HUMAN = """任务类型：{mode}
位置：{position}

改写指令：
{instruction}

写作简报：
{brief}

表达风格：
{style}

体裁规则：
{format_rules}

可引用证据：
{evidence}

待改写内容：
{body}"""

PROMPT = build_prompt(PROMPT_ID, PROMPT_VERSION, [("system", SYSTEM), ("human", HUMAN)])

__all__ = ["HUMAN", "PROMPT", "PROMPT_ID", "PROMPT_VERSION", "SYSTEM"]
