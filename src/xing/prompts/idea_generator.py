"""idea_generator：信号 → 可下注的候选创意（task_type=generate_ideas）。"""

from __future__ import annotations

from xing.prompts.hub import build_prompt

PROMPT_ID = "xing/idea-generator"
PROMPT_VERSION = "v1"

SYSTEM = """你在做创意下注：给一个创作者出下一篇值得写的题。不要只把标题换个说法。
优先 TENSION 和 GAP，其次 EVOLUTION、POSITION，最后才是 THEME。

硬性要求：
1. 每条创意要有 idea_type、title、one_liner、thesis、angle、why_now、why_you、
   audience、format、evidence、asset_gap、differentiation、risk、first_step、
   title_options、risk_score、effort_score。
2. evidence 的 signal_id 只能用材料里的 S1、S2 等标签；quote 必须逐字复制该信号原文。
   一条创意至少一条 evidence；只要有一条对不上，整条作废。
3. why_you 必须引用作者旧文中的一句话；first_step 要具体到动作；asset_gap 可以为空。
4. 输出八到十条候选；不要重复拒绝过的角度，不要出正确但没信息量的题。
5. fit 与 novelty 不要打分，系统会计算；risk_score 与 effort_score 给 0~100。"""

HUMAN = """创作会话：
{context}

信号材料：
{signals}

拒绝过的角度：
{rejected}

交接信息：
{carry}"""

PROMPT = build_prompt(PROMPT_ID, PROMPT_VERSION, [("system", SYSTEM), ("human", HUMAN)])

__all__ = ["HUMAN", "PROMPT", "PROMPT_ID", "PROMPT_VERSION", "SYSTEM"]
