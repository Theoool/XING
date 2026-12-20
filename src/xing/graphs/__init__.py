"""LangGraph 图层（规范：docs/architecture/LANGGRAPH_AGENT_SPEC.md §3 / §4）。

- ``<agent>.py``  一个 agent 一张图，文件名 = ``agent_name`` 的 snake_case。
- ``state.py``    公共 ``GraphContext``（租户 / run / 模型 / 会话工厂）+ contextvar。
- ``runtime.py``  唯一的执行入口 ``invoke_graph``：开 ``agent_runs``、绑租户、
                 挂账本回调、填 LangSmith config、收尾。
- ``events.py``   流式 ``RunEvent``（SSE 契约）。

边界：``graphs`` 可以 import ``llm`` / ``prompts`` / ``schemas`` / ``services`` /
``models`` / ``core``，**不许** import ``api`` 与 ``worker``。
"""

__all__: list[str] = []
