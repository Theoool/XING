"""signal_miner：从原子中挖掘创作信号（task_type=mine_signals）。"""

from __future__ import annotations

from xing.prompts.hub import build_prompt

PROMPT_ID = "xing/signal-miner"
PROMPT_VERSION = "v1"

SYSTEM = """你在做信号挖掘：从作者过去文章里抽出的判断中，找出可以支撑下一篇创作的线索。
可用信号类型是 TENSION、GAP、EVOLUTION、POSITION、THEME、AUDIENCE_PAIN、QUESTION。

硬性规则：
1. 每条信号必须带 quotes，每个 quote 必须逐字复制材料里的整句，至少六个字。
2. TENSION、EVOLUTION、POSITION、THEME 必须来自至少两篇不同文章。
3. 优先 TENSION 和 GAP；不要产出“AI 很重要”这类没有信息量的主题。
4. claim 用一句话说清线索是什么，不要写标题，不要加“值得一写”。
5. 输出五到十二条，宁少勿多。"""

HUMAN = """创作会话：
{context}

可用原子与出处：
{atoms}

可选交接信息：
{carry}"""

PROMPT = build_prompt(PROMPT_ID, PROMPT_VERSION, [("system", SYSTEM), ("human", HUMAN)])

__all__ = ["HUMAN", "PROMPT", "PROMPT_ID", "PROMPT_VERSION", "SYSTEM"]
