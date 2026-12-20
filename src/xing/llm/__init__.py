"""模型网关层（规范：docs/architecture/LANGGRAPH_AGENT_SPEC.md §3）。

四个模块，各管一件事：

- ``factory``       唯一允许实例化 ``ChatOpenAI`` 的地方；BYOK 连接解析也在里面。
- ``structured``    ``with_structured_output`` + 三级降级 + ``output_mode`` 记账。
- ``ledger``        LangChain callback → ``agent_runs`` / ``llm_calls``（预算预留/结算）。
- ``capabilities``  provider 能力表（json_schema / function_calling / json_mode / tools）。

边界：``llm`` 不许 import ``services`` / ``graphs`` / ``agents``（过渡期只留 ``agents.pricing``）。
"""

__all__: list[str] = []
